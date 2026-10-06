import { useCallback, useEffect, useRef, useState } from "react";
import {
  AuthUser,
  ExpertInfo,
  SkillInfo,
  fetchExperts,
  fetchSessionMessages,
  fetchSessionTaskLedger,
  fetchSkills,
  getWorkRoot,
  sendAgentStream,
} from "../api";
import type { ChatMessage, RunTrace, StreamEvent, TaskLedgerView } from "../types";
import { expertHint, skillHint, skillLabel } from "../labels";
import { TaskLedgerPanel, mergeTaskLedgerEvent } from "./TaskLedgerPanel";
import { renderMarkdown } from "../markdown";
import { EMPTY_TRACE, reduceTrace, RunTracePanel } from "./RunTracePanel";

const SESSION_KEY = "spark_mobile_session";

interface Props {
  user: AuthUser;
  onLogout: () => void;
}

function PinIcon() {
  return (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden>
      <path d="M16 3l5 5-3 1-3 3 1 5-2 2-4-4-3 3-1-1 3-2" />
      <path d="M3 16l3 3" />
    </svg>
  );
}

/**
 * 移动端对话页 —— 手机下发任务、电脑上的 agent 执行。
 *
 * 它本身不含任何执行逻辑：把用户输入交给 sendAgentStream，
 * 后端在电脑上跑 agent_loop（工具受【处理范围】约束），结果用 SSE 推回来。
 * 事件契约与桌面端 Workspace 完全一致，这里只是把展示做成单栏手机版。
 *
 * 会话 id 存 localStorage：刷新或切去文件页再回来，续的还是同一个会话。
 */
export default function MobileChat({ user, onLogout }: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [live, setLive] = useState<{ status: string; text: string } | null>(null);
  // Wave 5 子项4：运行过程观测（技能/引用行号/工具状态/审批/未完成项）。
  // 只收结构化观测字段，内部 Prompt 不会进入这里，也不会被渲染。
  const [trace, setTrace] = useState<RunTrace>(EMPTY_TRACE);
  const [thinking, setThinking] = useState(false);
  const [input, setInput] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(() =>
    localStorage.getItem(SESSION_KEY),
  );
  // 后端中途提问（stopped_by=ask_user）时记下 run_id，下一条消息作为回答续跑。
  const [pendingRunId, setPendingRunId] = useState<string | null>(null);
  const [workRoot, setWorkRoot] = useState("");
  const [error, setError] = useState<string | null>(null);
  // 技能：和桌面端同一套清单（内置 + 后装的技能包），选中后随指令一起发给后端
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [skillId, setSkillId] = useState<string | null>(null);
  // 专家：和桌面端同一套清单；选中后由专家统管人设/技能（null = 默认专家）
  const [experts, setExperts] = useState<ExpertInfo[]>([]);
  const [expertId, setExpertId] = useState<string | null>(null);
  // M03：任务步骤条。事件合并语义与桌面端同一份（TaskLedgerPanel.mergeTaskLedgerEvent）。
  const [taskLedger, setTaskLedger] = useState<TaskLedgerView | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  const refreshWorkRoot = useCallback(() => {
    getWorkRoot()
      .then(setWorkRoot)
      .catch(() => setWorkRoot(""));
  }, []);

  const refreshSkills = useCallback(() => {
    fetchSkills()
      .then((data) => {
        setSkills(data.skills);
        // 选中的技能被卸载了就退回默认，避免发一个后端不认识的 id
        setSkillId((cur) => (cur && data.skills.some((s) => s.id === cur) ? cur : data.default));
      })
      .catch(() => setSkills([]));
  }, []);

  const refreshExperts = useCallback(() => {
    fetchExperts()
      .then((data) => setExperts(data.experts))
      .catch(() => setExperts([]));
  }, []);

  useEffect(() => {
    refreshWorkRoot();
    refreshSkills();
    refreshExperts();
    // 从文件页 / 技能页切回对话页时，处理范围和技能列表可能刚改过，重新取一次
    const onFocus = () => {
      refreshWorkRoot();
      refreshSkills();
      refreshExperts();
    };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [refreshWorkRoot, refreshSkills, refreshExperts]);

  useEffect(() => {
    const sid = localStorage.getItem(SESSION_KEY);
    if (!sid) return;
    fetchSessionMessages(sid)
      .then((ms) =>
        setMessages(
          ms.map((m) => ({
            role: m.role === "user" ? "user" : "assistant",
            content: m.content,
          })),
        ),
      )
      .catch(() => {
        /* 会话可能已被清理，当作新会话即可 */
      });
    // 刷新/切页回来：账本最后一次快照从会话接口恢复（失败就当没有步骤条）
    fetchSessionTaskLedger(sid).then(setTaskLedger).catch(() => setTaskLedger(null));
  }, []);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, live]);

  // 把过程事件翻译成一行人话（与桌面端同一套映射）。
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
      default:
        return "";
    }
  };

  const send = async () => {
    const text = input.trim();
    if (!text || thinking) return;
    const resumeRunId = pendingRunId;
    setInput("");
    setError(null);
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setThinking(true);
    setTrace(EMPTY_TRACE);          // 新一轮重置过程面板
    setLive({ status: "正在连接…", text: "" });
    try {
      await sendAgentStream(
        text,
        sessionId,
        expertId ? null : skillId,
        (e) => {
          // 先把结构化观测事件收进过程面板（skill/rag/citation/tool/ask）。
          setTrace((prev) => reduceTrace(prev, e));
          if (e.type === "session") {
            setSessionId(String(e.session_id));
            localStorage.setItem(SESSION_KEY, String(e.session_id));
          } else if (e.type === "task_ledger" || e.type === "task_ledger_changed") {
            setTaskLedger((prev) => mergeTaskLedgerEvent(prev, e));
          } else if (e.type === "delta") {
            setLive((prev) => ({
              status: prev?.status ?? "正在生成…",
              text: (prev?.text ?? "") + String(e.text ?? ""),
            }));
          } else if (e.type === "done") {
            const ledgerEvents = Array.isArray(e.run_events)
              ? e.run_events.filter((ev: StreamEvent) => ev.type === "task_ledger_changed")
              : [];
            const latestLedgerEvent = ledgerEvents[ledgerEvents.length - 1];
            if (latestLedgerEvent) {
              setTaskLedger((prev) => mergeTaskLedgerEvent(prev, latestLedgerEvent));
            }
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
        },
        resumeRunId,
        resumeRunId ? text : null,
      );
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

  const newChat = () => {
    localStorage.removeItem(SESSION_KEY);
    setSessionId(null);
    setPendingRunId(null);
    setMessages([]);
    setTaskLedger(null);
    setError(null);
  };

  return (
    <div className="mchat">
      <header className="mchat-head">
        <button
          className="mchat-head-btn"
          onClick={() => (window.location.hash = "#/files")}
        >
          文件
        </button>
        <div className="mchat-title">
          Spark 助手<small>（{user.username}）</small>
        </div>
        <button className="mchat-head-btn" onClick={newChat}>
          新对话
        </button>
        <button className="mchat-head-btn" onClick={onLogout}>
          退出
        </button>
      </header>

      <div className="mfiles-workroot">
        <span className="mfiles-workroot-label">
          <PinIcon /> 处理范围
        </span>
        <span className="mfiles-workroot-value">
          {workRoot ? `只会在「${workRoot}」里改动` : "未设置（默认只动你的笔记）"}
        </span>
      </div>

      <div className="mchat-scroll" ref={scrollRef}>
        {messages.length === 0 && !live && (
          <div className="mchat-welcome">
            <h3>让电脑上的助手干活</h3>
            <p>
              先在「文件」里选一个文件夹作为处理范围，
              <br />
              再回到这里下指令。
            </p>
            <div className="mchat-hints">
              <span>看看这个文件夹里有什么</span>
              <span>把这个文件夹里的笔记整理一下</span>
            </div>
          </div>
        )}

        {messages.map((m, i) => (
          <div key={i} className={`bubble-row${m.role === "user" ? " user" : ""}`}>
            <div className={`bubble${m.error ? " error" : ""}`}>
              <div className="bubble-text">{renderMarkdown(m.content)}</div>
              {m.meta && (
                <div className="mchat-meta">
                  {m.meta.rounds} 轮 · {m.meta.seconds.toFixed(1)}s
                  {m.meta.toolCalls.length > 0 && ` · ${m.meta.toolCalls.length} 次工具调用`}
                  {m.meta.stopped_by === "ask_user" && " · 等你回答"}
                </div>
              )}
              {m.meta && m.meta.toolCalls.length > 0 && (
                <details className="mchat-tools">
                  <summary>查看工具调用</summary>
                  {m.meta.toolCalls.map((t, j) => (
                    <div key={j} className="mchat-tool">
                      <code>{t.tool}</code>
                      <span>{t.result}</span>
                    </div>
                  ))}
                </details>
              )}
            </div>
          </div>
        ))}

        {live && (
          <div className="bubble-row">
            <div className="bubble live">
              <div className="live-status">{live.status}</div>
              {live.text && <div className="live-text">{live.text}</div>}
            </div>
          </div>
        )}

        {/* M03：任务步骤条（多步任务时显示当前进行到哪一步） */}
        {taskLedger && <TaskLedgerPanel ledger={taskLedger} />}

        {/* Wave 5 子项4：过程观测面板（技能/引用/工具/审批/未完成项，不含内部 Prompt） */}
        <RunTracePanel trace={trace} />
      </div>

      {error && <div className="error-banner">{error}</div>}

      <div className="mchat-skillbar">
        {/* 一条「帮我做」：普通用户不需要知道专家/技能的区别 */}
        <div className="skill-bar" role="group" aria-label="选择要做的事">
          <span className="bar-label">帮我做</span>
          <button
            title="什么都可以问"
            className={"helper-chip" + (expertId === null && skillId === null ? " active" : "")}
            onClick={() => { setExpertId(null); setSkillId(null); }}
            disabled={thinking}
          >
            什么都能问
          </button>
          {experts
            .filter((x) => x.id !== "notes-butler")
            .map((x) => (
            <button
              key={x.id}
              title={expertHint(x)}
              className={"helper-chip" + (expertId === x.id ? " active" : "")}
              onClick={() => setExpertId(x.id)}
              disabled={thinking}
            >
              {x.name}
            </button>
          ))}
          {skills
            .filter((s) => s.id !== "general")
            .map((s) => (
              <button
                key={s.id}
                title={skillHint(s)}
                className={"helper-chip" + (expertId === null && skillId === s.id ? " active" : "")}
                onClick={() => { setExpertId(null); setSkillId(s.id); }}
                disabled={thinking}
              >
                {skillLabel(s)}
              </button>
            ))}
          <button
            className="skill-chip skill-chip-manage"
            onClick={() => (window.location.hash = "#/experts")}
          >
            ＋ 更多
          </button>
        </div>
      </div>

      <div className="mchat-composer">
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={pendingRunId ? "回答上面的问题…" : "说要做什么，我来帮你办…"}
          rows={2}
        />
        <button className="send" onClick={send} disabled={thinking || !input.trim()}>
          {thinking ? "运行中…" : "发送"}
        </button>
      </div>
    </div>
  );
}