import { useCallback, useEffect, useRef, useState } from "react";
import Sidebar from "./Sidebar";
import Chat from "./Chat";
import MemoryReview from "./MemoryReview";
import SkillMarket from "./SkillMarket";
import ConnectorMarket from "./ConnectorMarket";
import ExpertMarket from "./ExpertMarket";
import Knowledge from "./Knowledge";
import {
  AuthUser,
  ExpertInfo,
  SessionInfo,
  SkillInfo,
  cancelRun,
  fetchExperts,
  fetchHealth,
  fetchPendingRun,
  fetchSessionMessages,
  fetchSessionTaskLedger,
  fetchSessions,
  fetchSkills,
  sendAgentStream,
} from "../api";
import { ChatMessage, RunState, StreamEvent, TaskLedgerView } from "../types";
import { mergeTaskLedgerEvent } from "./TaskLedgerPanel";
import { EMPTY_RUN, reduceRun, startRun } from "./RunLine";
import Automations from "./Automations";

interface Props {
  user: AuthUser;
  onLogout: () => void;
  /**
   * 由 App.tsx 按 hash 路由传下来（chat / memories / skills / connectors / experts）。
   * 面板的开关权交给路由，侧栏只负责改 hash —— 避免"两套状态互相打架"。
   */
  forcePanel?: string;
}

/** 会话恢复时，账本快照没有配套的过程步骤，用一个"已收尾"的运行状态把它挂上。 */
function restoredRun(ledger: TaskLedgerView | null): RunState {
  return ledger ? { phase: "done", steps: [], startedAt: null, endedAt: null } : EMPTY_RUN;
}

function panelFromHash(): string {
  const panel = window.location.hash.replace(/^#\/?/, "").split("/")[0] || "chat";
  return panel === "files" ? "knowledge" : panel;
}

/**
 * 登录之后的主界面：左侧会话列表 + 右侧对话。
 *
 * 这里的每个请求都会自动带上登录凭证（见 api.ts），
 * 所以如果 token 在别处失效了，接口会回 401，页面会被送回登录页。
 */
export default function Workspace({ user, onLogout, forcePanel }: Props) {
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [thinking, setThinking] = useState(false);
  // 正在进行的这一次运行：过程状态 + 账本。跑完会整体搬进那条助手消息。
  const [run, setRun] = useState<RunState>(EMPTY_RUN);
  const [taskLedger, setTaskLedger] = useState<TaskLedgerView | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [online, setOnline] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 窄屏（手机）上侧栏是抽屉：默认收起，点汉堡打开，选中会话后自动合上。
  const [sidebarOpen, setSidebarOpen] = useState(false);
  // 主区显示哪一块：跟着 hash 路由走（侧栏改 hash，这里跟着重渲染）。
  const [route, setRoute] = useState(panelFromHash);
  // 技能列表与当前选中项（null = 服务端默认技能）
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [skillId, setSkillId] = useState<string | null>(null);
  // 专家列表与当前选中项（null = 默认专家 notes-butler）
  const [experts, setExperts] = useState<ExpertInfo[]>([]);
  const [expertId, setExpertId] = useState<string | null>(null);
  const [knowledgeDraftSessionId, setKnowledgeDraftSessionId] = useState<string | null>(null);
  // ASK_USER 暂停后，下一条用户消息要恢复同一个运行，而不是重新规划一遍。
  const [pendingRunId, setPendingRunId] = useState<string | null>(null);
  const LAST_SESSION_KEY = "spark.lastSessionId";
  const keepNewChatEmpty = useRef(false);

  /**
   * 事件回调是同步跑的（一帧接一帧），React 的 setState 却要等到批处理结束才生效。
   * 所以回调里要读的「最新值」不能靠 state，得同时落在 ref 上 —— 否则同一批里
   * 先到的 task_ledger_changed 会被后到的 done 读成旧值。
   */
  const ledgerRef = useRef<TaskLedgerView | null>(null);
  const runRef = useRef<RunState>(EMPTY_RUN);
  const runIdRef = useRef<string | null>(null);

  const putLedger = (next: TaskLedgerView | null) => {
    ledgerRef.current = next;
    setTaskLedger(next);
  };
  const putRun = (next: RunState) => {
    runRef.current = next;
    setRun(next);
  };
  const putRunId = (next: string | null) => {
    runIdRef.current = next;
    setRunId(next);
  };

  // 顶栏标题：选了什么助手就显示什么，否则显示默认的「笔记管家」
  const activeExpertName = experts.find((x) => x.id === expertId)?.name ?? "";

  // 路由同步：hash 变了就更新；App 用 forcePanel 直接下发时也认。
  useEffect(() => {
    const onHash = () => setRoute(panelFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  useEffect(() => {
    if (forcePanel && forcePanel !== "chat") setRoute(forcePanel);
  }, [forcePanel]);

  const refreshSessions = useCallback(() => {
    fetchSessions().then(setSessions).catch(() => setSessions([]));
  }, []);

  useEffect(() => {
    fetchHealth().then(setOnline);
    refreshSessions();
    const timer = setInterval(() => fetchHealth().then(setOnline), 10000);
    return () => clearInterval(timer);
  }, [refreshSessions]);

  useEffect(() => {
    if (currentId || sessions.length === 0 || keepNewChatEmpty.current) return;
    const remembered = localStorage.getItem(LAST_SESSION_KEY);
    const session = sessions.find((item) => item.id === remembered) ?? sessions[0];
    if (session) pickSession(session.id);
  }, [currentId, sessions]);

  const loadSkills = useCallback(() => {
    fetchSkills()
      .then((data) => {
        setSkills(data.skills);
        // 首次进入默认选中服务端默认技能；选中的技能被卸载了就退回默认，
        // 否则技能条会留着一个后端已经不认识的 id，下一句话就会被 400 拦下。
        setSkillId((cur) => (cur && data.skills.some((s) => s.id === cur) ? cur : data.default));
      })
      .catch(() => setSkills([]));
  }, []);

  useEffect(() => {
    loadSkills();
  }, [loadSkills]);

  const loadExperts = useCallback(() => {
    fetchExperts()
      .then((data) => setExperts(data.experts))
      .catch(() => setExperts([]));
  }, []);

  useEffect(() => {
    loadExperts();
  }, [loadExperts]);

  const pickSession = (id: string) => {
    keepNewChatEmpty.current = false;
    window.location.hash = "#/chat";
    setSidebarOpen(false); // 手机抽屉点完就合上
    setCurrentId(id);
    localStorage.setItem(LAST_SESSION_KEY, id);
    setError(null);
    setPendingRunId(null);
    putLedger(null);
    putRun(EMPTY_RUN);
    Promise.all([
      fetchSessionMessages(id),
      fetchPendingRun(id),
      // 任务步骤条是"锦上添花"：它 404（会话刚建/已被删）不该让整屏变成报错。
      // 这里单独兜住，失败就当"没有步骤条"，对话正文照常加载。
      fetchSessionTaskLedger(id).catch(() => null),
    ])
      .then(([stored, pending, ledger]) => {
        // 只显示对话正文（user / assistant）；工具细节在运行线展开后看
        const view: ChatMessage[] = stored
          .filter((m) => m.role === "user" || m.role === "assistant")
          .map((m) => ({ role: m.role as "user" | "assistant", content: m.content }));
        // 刷新回来时把账本快照挂到最后一条助手消息上，过程不会因为刷新就消失。
        if (ledger && view.length) {
          for (let i = view.length - 1; i >= 0; i--) {
            if (view[i].role === "assistant") {
              view[i] = { ...view[i], run: restoredRun(ledger), ledger };
              break;
            }
          }
        }
        setMessages(view);
        putLedger(ledger);
        setPendingRunId(pending.pending && pending.run_id ? pending.run_id : null);
      })
      .catch((e) => {
        // 后端的 404 文案是给接口看的（"会话不存在，或者它不属于当前账号"），
        // 直接甩到界面上对用户没意义。
        const raw = String(e?.message ?? e);
        setError(
          raw.includes("404")
            ? "这个对话找不到了（可能刚被删除）。点左侧「开始新对话」重新开一个。"
            : raw,
        );
      });
  };

  const newChat = () => {
    // Prevent the auto-select effect from immediately restoring the last session.
    keepNewChatEmpty.current = true;
    window.location.hash = "#/chat";
    setCurrentId(null);
    setMessages([]);
    setError(null);
    setPendingRunId(null);
    putLedger(null);
    putRun(EMPTY_RUN);
    putRunId(null);
  };

  const collectKnowledge = () => {
    if (!currentId) return;
    setKnowledgeDraftSessionId(currentId);
    window.location.hash = "#/knowledge";
  };
  const clearKnowledgeDraftSession = useCallback(() => setKnowledgeDraftSessionId(null), []);

  const applyTaskLedgerEvent = (event: StreamEvent) => {
    putLedger(mergeTaskLedgerEvent(ledgerRef.current, event));
  };

  const send = async (text: string) => {
    const resumeRunId = pendingRunId;
    setError(null);
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setThinking(true);
    setCancelling(false);
    putLedger(null); // 新的一轮，账本重新算
    putRunId(null);
    putRun(startRun(Date.now()));

    try {
      await sendAgentStream(
        text,
        currentId,
        // 选了专家就交给专家统管，此时技能让位（后端按专家的技能集收窄）
        expertId ? null : skillId,
        (e) => {
          // 每帧都带 run_id：拿到就能停。用户按「停下」时用的就是它。
          if (e.run_id && !runIdRef.current) putRunId(String(e.run_id));

          if (e.type === "session") {
            setCurrentId(e.session_id);
            localStorage.setItem(LAST_SESSION_KEY, e.session_id);
          } else if (e.type === "task_ledger" || e.type === "task_ledger_changed") {
            applyTaskLedgerEvent(e);
          } else if (e.type === "delta") {
            // 正文边流边进 run.draft，用和最终一致的排版渲染
            putRun({ ...runRef.current, phase: "writing", draft: (runRef.current.draft ?? "") + String(e.text ?? "") });
          } else if (e.type === "done") {
            const ledgerEvents = Array.isArray(e.run_events)
              ? e.run_events.filter((event: StreamEvent) => event.type === "task_ledger_changed")
              : [];
            const latestLedgerEvent = ledgerEvents[ledgerEvents.length - 1];
            if (latestLedgerEvent) applyTaskLedgerEvent(latestLedgerEvent);

            setPendingRunId(
              e.stopped_by === "ask_user" && e.run_id ? String(e.run_id) : null,
            );

            // 把这一轮的过程原样挂到消息上，所以「跑完」那一刻界面不发生跳变。
            const settled = reduceRun(runRef.current, e, Date.now());
            setMessages((prev) => [
              ...prev,
              {
                role: "assistant",
                content: String(e.answer ?? ""),
                run: { ...settled, draft: undefined },
                ledger: ledgerRef.current,
              },
            ]);
            putRun(EMPTY_RUN);
            refreshSessions();
          } else if (e.type === "error") {
            const settled = reduceRun(runRef.current, e, Date.now());
            setMessages((prev) => [
              ...prev,
              { role: "assistant", content: String(e.message ?? "出错了"), error: true, run: settled },
            ]);
            putRun(EMPTY_RUN);
            setError(String(e.message ?? "出错了"));
          } else {
            putRun(reduceRun(runRef.current, e, Date.now()));
          }
        },
        resumeRunId,
        resumeRunId ? text : null,
        expertId,
      );
    } catch (e: any) {
      putRun(EMPTY_RUN);
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: String(e?.message ?? e), error: true },
      ]);
      setError(String(e?.message ?? e));
    } finally {
      setThinking(false);
      setCancelling(false);
    }
  };

  /** 停下当前运行。后端在下一个安全边界收手，所以这里只是"提出请求"。 */
  const stop = async () => {
    const id = runIdRef.current;
    if (!id || cancelling) return;
    setCancelling(true);
    try {
      await cancelRun(id);
    } catch (e: any) {
      setCancelling(false);
      setError(String(e?.message ?? e));
    }
  };

  return (
    <div className="app">
      <Sidebar
        sessions={sessions}
        currentId={currentId}
        onPick={pickSession}
        onNew={newChat}
        online={online}
        user={user}
        onLogout={onLogout}
        open={sidebarOpen}
        route={route}
      />
      <div className="main">
        {/* 顶栏：标题居中，右侧放状态（对齐主流聊天产品的顶栏观感） */}
        <header className="topbar">
          <button
            className="hamburger"
            aria-label="打开会话列表"
            onClick={() => setSidebarOpen((v) => !v)}
          >
            ☰
          </button>
          <div className="topbar-title">
            {route === "chat"
              ? activeExpertName || "笔记管家"
              : route === "memories"
                ? "记忆"
                : route === "knowledge"
                  ? "项目知识"
                  : route === "automations"
                    ? "定时任务"
                    : ["experts", "skills", "connectors"].includes(route)
                      ? "能力中心"
                      : "专家"}
          </div>
          <div className="topbar-right">
            <span className={"topbar-status" + (online ? " on" : "")}>
              <span className="topbar-dot" data-online={online} />
              {online ? "可以用了" : "未连接"}
            </span>
          </div>
        </header>

        {error && <div className="error-banner">{error}</div>}
        {route === "knowledge" ? <Knowledge
          onOpenSession={pickSession}
          draftSessionId={knowledgeDraftSessionId}
          onDraftConsumed={clearKnowledgeDraftSession}
        />
          : route === "skills" ? <SkillMarket onChanged={loadSkills} />
          : route === "memories" ? <MemoryReview />
          : route === "connectors" ? <ConnectorMarket />
          : route === "experts" ? <ExpertMarket />
          : route === "automations" ? <Automations />
          : <Chat
            messages={messages}
            thinking={thinking}
            disabled={!online}
            onSend={send}
            run={run}
            ledger={taskLedger}
            onCancel={stop}
            cancelling={cancelling}
            waiting={!!pendingRunId}
            skills={skills}
            skillId={skillId}
            onSkillChange={setSkillId}
            experts={experts}
            expertId={expertId}
            onExpertChange={setExpertId}
            onCollectKnowledge={collectKnowledge}
          />}
      </div>
    </div>
  );
}
