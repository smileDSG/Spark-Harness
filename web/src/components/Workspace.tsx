import { useCallback, useEffect, useRef, useState } from "react";
import Sidebar from "./Sidebar";
import Chat from "./Chat";
import MemoryReview from "./MemoryReview";
import {
  AuthUser,
  SessionInfo,
  SkillInfo,
  fetchHealth,
  fetchPendingRun,
  fetchSessionMessages,
  fetchSessionTaskLedger,
  fetchSessions,
  fetchSkills,
  sendAgentStream,
} from "../api";
import { ChatMessage, StreamEvent, TaskLedgerView } from "../types";

interface Props {
  user: AuthUser;
  onLogout: () => void;
}

const LEDGER_STATUS_LABELS: Record<string, string> = {
  pending: "待开始",
  running: "进行中",
  paused: "已暂停",
  completed: "已完成",
  failed: "失败",
  blocked: "已阻塞",
  done: "已完成",
};

const STEP_STATUS_LABELS: Record<string, string> = {
  pending: "待执行",
  running: "执行中",
  done: "已完成",
  failed: "失败",
  blocked: "已阻塞",
};

function TaskLedgerPanel({ ledger }: { ledger: TaskLedgerView }) {
  const steps = Array.isArray(ledger.steps) ? ledger.steps : [];
  const status = ledger.status ?? "running";
  return (
    <section className="ledger-panel" aria-live="polite" aria-label="任务步骤状态">
      <div className="ledger-panel-head">
        <div className="ledger-title">
          <strong>任务步骤</strong>
          <span className={"ledger-status ledger-status-" + status}>
            {LEDGER_STATUS_LABELS[status] ?? status}
          </span>
        </div>
        <span className="ledger-next">
          下一步：{ledger.next_action ?? "继续处理"}
        </span>
      </div>
      {steps.length > 0 && (
        <ol className="ledger-steps">
          {steps.map((step) => (
            <li
              className={"ledger-step ledger-step-" + step.status}
              key={step.id}
              aria-current={ledger.current_step_id === step.id ? "step" : undefined}
            >
              <span className="ledger-step-index">{step.id}</span>
              <span className="ledger-step-status">
                {STEP_STATUS_LABELS[step.status] ?? step.status}
              </span>
            </li>
          ))}
        </ol>
      )}
      <div className="ledger-meta">
        <span>证据 {ledger.evidence_count ?? 0}</span>
        <span>错误 {ledger.error_count ?? 0}</span>
      </div>
    </section>
  );
}

/**
 * 登录之后的主界面：左侧会话列表 + 右侧对话。
 *
 * 这里的每个请求都会自动带上登录凭证（见 api.ts），
 * 所以如果 token 在别处失效了，接口会回 401，页面会被送回登录页。
 */
export default function Workspace({ user, onLogout }: Props) {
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
  const [memoriesOpen, setMemoriesOpen] = useState(false);
  // 技能列表与当前选中项（null = 服务端默认技能）
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [skillId, setSkillId] = useState<string | null>(null);
  // ASK_USER 暂停后，下一条用户消息要恢复同一个运行，而不是重新规划一遍。
  const [pendingRunId, setPendingRunId] = useState<string | null>(null);
  const [taskLedger, setTaskLedger] = useState<TaskLedgerView | null>(null);
  const LAST_SESSION_KEY = "spark.lastSessionId";
  const keepNewChatEmpty = useRef(false);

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

  useEffect(() => {
    fetchSkills()
      .then((data) => {
        setSkills(data.skills);
        setSkillId((cur) => cur ?? data.default); // 首次进入默认选中服务端默认技能
      })
      .catch(() => setSkills([]));
  }, []);

  const pickSession = (id: string) => {
    keepNewChatEmpty.current = false;
    setMemoriesOpen(false);
    setSidebarOpen(false); // 手机抽屉点完就合上
    setCurrentId(id);
    localStorage.setItem(LAST_SESSION_KEY, id);
    setError(null);
    setPendingRunId(null);
    setTaskLedger(null);
    Promise.all([
      fetchSessionMessages(id),
      fetchPendingRun(id),
      fetchSessionTaskLedger(id),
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
      .catch((e) => setError(String(e.message ?? e)));
  };

  const newChat = () => {
    // Prevent the auto-select effect from immediately restoring the last session.
    keepNewChatEmpty.current = true;
    setMemoriesOpen(false);
    setCurrentId(null);
    setMessages([]);
    setError(null);
    setPendingRunId(null);
    setTaskLedger(null);
  };

  const applyTaskLedgerEvent = (event: StreamEvent) => {
    const payload = event.type === "task_ledger_changed"
      ? { ...event, ...(event.payload ?? {}) }
      : event;
    setTaskLedger((previous) => ({
      ...previous,
      task_id: payload.task_id ?? previous?.task_id,
      ledger_event_id: Number(payload.ledger_event_id ?? previous?.ledger_event_id ?? 0),
      ledger_event_type: payload.ledger_event_type ?? previous?.ledger_event_type,
      status: payload.status ?? previous?.status,
      next_action: payload.next_action ?? previous?.next_action,
      current_step_id:
        payload.current_step_id === undefined
          ? previous?.current_step_id
          : payload.current_step_id,
      steps: Array.isArray(payload.steps)
        ? payload.steps.map((step: { id: number; status: string }) => ({
          id: Number(step.id),
          status: String(step.status),
        }))
        : previous?.steps ?? [],
      evidence_count: Number(payload.evidence_count ?? previous?.evidence_count ?? 0),
      error_count: Number(payload.error_count ?? previous?.error_count ?? 0),
    }));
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
      await sendAgentStream(text, currentId, skillId, (e) => {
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
        onMemories={() => { setMemoriesOpen(true); setSidebarOpen(false); }}
        memoriesOpen={memoriesOpen}
        online={online}
        user={user}
        onLogout={onLogout}
        open={sidebarOpen}
      />
      <div className="main">
        <button
          className="hamburger"
          aria-label="打开会话列表"
          onClick={() => setSidebarOpen((v) => !v)}
        >
          ☰
        </button>
        {error && <div className="error-banner">{error}</div>}
        {!memoriesOpen && taskLedger && <TaskLedgerPanel ledger={taskLedger} />}
        {memoriesOpen ? <MemoryReview /> : <Chat
          messages={messages}
          thinking={thinking}
          disabled={!online}
          onSend={send}
          live={live}
          skills={skills}
          skillId={skillId}
          onSkillChange={setSkillId}
        />}
      </div>
    </div>
  );
}
