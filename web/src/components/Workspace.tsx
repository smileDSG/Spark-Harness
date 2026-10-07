import { useCallback, useEffect, useRef, useState } from "react";
import Sidebar from "./Sidebar";
import Chat from "./Chat";
import MemoryReview from "./MemoryReview";
import SkillMarket from "./SkillMarket";
import ConnectorMarket from "./ConnectorMarket";
import ExpertMarket from "./ExpertMarket";
import Files from "./Files";
import {
  AuthUser,
  ExpertInfo,
  SessionInfo,
  SkillInfo,
  fetchExperts,
  fetchHealth,
  fetchPendingRun,
  fetchSessionMessages,
  fetchSessionTaskLedger,
  fetchSessions,
  fetchSkills,
  sendAgentStream,
} from "../api";
import { ChatMessage, StreamEvent, TaskLedgerView } from "../types";
import { TaskLedgerPanel, mergeTaskLedgerEvent } from "./TaskLedgerPanel";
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

/** hash 路由段 → 主区显示哪一块 */
function panelFromHash(): { memories: boolean; market: boolean; connectors: boolean; experts: boolean; automations: boolean } {
  const r = (window.location.hash.replace(/^#\/?/, "").split("/")[0] || "chat").toLowerCase();
  return {
    memories: r === "memories",
    market: r === "skills",
    connectors: r === "connectors",
    experts: r === "experts",
    automations: r === "automations",
  };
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
  // 流式进行中的实时状态：一行过程描述 + 已经吐出来的正文（草稿）。
  // done 帧到达时整个清空，换成正式的 assistant 气泡。
  const [live, setLive] = useState<{ status: string; text: string } | null>(null);
  const [online, setOnline] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 窄屏（手机）上侧栏是抽屉：默认收起，点汉堡打开，选中会话后自动合上。
  const [sidebarOpen, setSidebarOpen] = useState(false);
  // 主区显示哪一块：跟着 hash 路由走（侧栏改 hash，这里跟着重渲染）。
  const [route, setRoute] = useState(() => window.location.hash.replace(/^#\/?/, "").split("/")[0] || "chat");
  // 技能列表与当前选中项（null = 服务端默认技能）
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [skillId, setSkillId] = useState<string | null>(null);
  // 专家列表与当前选中项（null = 默认专家 notes-butler）
  const [experts, setExperts] = useState<ExpertInfo[]>([]);
  const [expertId, setExpertId] = useState<string | null>(null);
  // ASK_USER 暂停后，下一条用户消息要恢复同一个运行，而不是重新规划一遍。
  const [pendingRunId, setPendingRunId] = useState<string | null>(null);
  const [taskLedger, setTaskLedger] = useState<TaskLedgerView | null>(null);
  const LAST_SESSION_KEY = "spark.lastSessionId";
  const keepNewChatEmpty = useRef(false);

  // 顶栏标题：选了什么助手就显示什么，否则显示默认的「笔记管家」
  const activeExpertName = experts.find((x) => x.id === expertId)?.name ?? "";

  // 路由同步：hash 变了就更新；App 用 forcePanel 直接下发时也认。
  useEffect(() => {
    const onHash = () =>
      setRoute(
        window.location.hash.replace(/^#\/?/, "").split("/")[0] || "chat",
      );
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  useEffect(() => {
    if (forcePanel && forcePanel !== "chat") setRoute(forcePanel);
  }, [forcePanel]);

  const memoriesOpen = route === "memories";
  const marketOpen = route === "skills";
  const connectorsOpen = route === "connectors";
  const expertsOpen = route === "experts";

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
    setTaskLedger(null);
    Promise.all([
      fetchSessionMessages(id),
      fetchPendingRun(id),
      // 任务步骤条是"锦上添花"：它 404（会话刚建/已被删）不该让整屏变成报错。
      // 这里单独兜住，失败就当"没有步骤条"，对话正文照常加载。
      fetchSessionTaskLedger(id).catch(() => null),
    ])
      .then(([stored, pending, ledger]) => {
        // 只显示对话正文（user / assistant）；工具摘要只在 trace 里看
        const view = stored
          .filter((m) => m.role === "user" || m.role === "assistant")
          .map((m) => ({ role: m.role as "user" | "assistant", content: m.content }));
        setMessages(view);
        setPendingRunId(pending.pending && pending.run_id ? pending.run_id : null);
        setTaskLedger(ledger);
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
    setTaskLedger(null);
  };

  const applyTaskLedgerEvent = (event: StreamEvent) => {
    setTaskLedger((previous) => mergeTaskLedgerEvent(previous, event));
  };

  // 把一帧过程事件翻译成一行人话（给左侧状态条用）。
  const describe = (e: StreamEvent): string => {
    switch (e.type) {
      case "status":
        return String(e.text ?? "");
      case "action":
        return String(e.reason ?? "");
      case "plan":
        return `拆成 ${e.steps.length} 步：${(e.steps as string[]).join(" → ")}`;
      case "replan":
        return `补充计划：${(e.steps as string[]).join(" → ")}`;
      case "tool_start":
        return `调用 ${e.name}…`;
      case "tool_result":
        return `${e.name} 完成`;
      case "reflect":
        return e.verdict === "enough" ? "信息够了，开始汇总" : "信息还不够，再查一步";
      case "task_ledger":
      case "task_ledger_changed":
        return "任务状态：" + String(
          e.status ?? e.payload?.status ?? e.ledger_event_type
          ?? e.payload?.ledger_event_type ?? "已更新",
        );
      default:
        return "";
    }
  };

  const send = async (text: string) => {
    const resumeRunId = pendingRunId;
    setError(null);
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setThinking(true);
    setLive({ status: "正在连接…", text: "" });
    try {
      await sendAgentStream(text, currentId, expertId ? null : skillId, (e) => {
        if (e.type === "session") {
          setCurrentId(e.session_id);
          localStorage.setItem(LAST_SESSION_KEY, e.session_id);
        } else if (e.type === "task_ledger" || e.type === "task_ledger_changed") {
          applyTaskLedgerEvent(e);
        } else if (e.type === "delta") {
          setLive((prev) => ({
            status: prev?.status ?? "正在生成…",
            text: (prev?.text ?? "") + String(e.text ?? ""),
          }));
        } else if (e.type === "done") {
          const ledgerEvents = Array.isArray(e.run_events)
            ? e.run_events.filter((event: StreamEvent) => event.type === "task_ledger_changed")
            : [];
          const latestLedgerEvent = ledgerEvents[ledgerEvents.length - 1];
          if (latestLedgerEvent) applyTaskLedgerEvent(latestLedgerEvent);
          setPendingRunId(
            e.stopped_by === "ask_user" && e.run_id ? String(e.run_id) : null,
          );
          setLive(null);
          setMessages((prev) => [
            ...prev,
            {
              role: "assistant",
              content: String(e.answer ?? ""),
              meta: {
                rounds: Number(e.rounds ?? 0),
                seconds: Number(e.seconds ?? 0),
                tokens: Number(e.tokens ?? 0),
                stopped_by: String(e.stopped_by ?? "done"),
                traceId: String(e.trace_id ?? ""),
                toolCalls: (e.tool_trace ?? [])
                  .filter((t: StreamEvent) => t.action === "tool")
                  .map((t: StreamEvent) => ({
                    tool: t.tool,
                    args: t.args,
                    result: t.result_preview,
                  })),
              },
            },
          ]);
          refreshSessions();
        } else if (e.type === "error") {
          setLive(null);
          setMessages((prev) => [
            ...prev,
            { role: "assistant", content: String(e.message ?? "出错了"), error: true },
          ]);
          setError(String(e.message ?? "出错了"));
        } else {
          const s = describe(e);
          if (s) setLive((prev) => ({ status: s, text: prev?.text ?? "" }));
        }
      }, resumeRunId, resumeRunId ? text : null);
    } catch (e: any) {
      setLive(null);
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: String(e?.message ?? e), error: true },
      ]);
      setError(String(e?.message ?? e));
    } finally {
      setThinking(false);
      setLive(null);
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
                ? "它记住了什么"
                : route === "skills"
                  ? "扩展能力"
                  : route === "connectors"
                    ? "外部服务"
                    : route === "files"
                      ? "我的文件"
                      : "可以交给谁"}
          </div>
          <div className="topbar-right">
            <span className={"topbar-status" + (online ? " on" : "")}>
              <span className="topbar-dot" data-online={online} />
              {online ? "可以用了" : "未连接"}
            </span>
          </div>
        </header>

        {error && <div className="error-banner">{error}</div>}
        {route === "chat" && taskLedger && <TaskLedgerPanel ledger={taskLedger} />}
        {route === "files" ? <Files user={user} />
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
            live={live}
            skills={skills}
            skillId={skillId}
            onSkillChange={setSkillId}
            experts={experts}
            expertId={expertId}
            onExpertChange={setExpertId}
          />}
      </div>
    </div>
  );
}
