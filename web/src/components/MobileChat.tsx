import { useCallback, useEffect, useRef, useState } from "react";
import {
  AuthUser,
  fetchSessionMessages,
  getWorkRoot,
  sendAgentStream,
} from "../api";
import type { ChatMessage, StreamEvent } from "../types";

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
 * 后端在电脑上跑 agent_loop（工具受【任务点】约束），结果用 SSE 推回来。
 * 事件契约与桌面端 Workspace 完全一致，这里只是把展示做成单栏手机版。
 *
 * 会话 id 存 localStorage：刷新或切去文件页再回来，续的还是同一个会话。
 */
export default function MobileChat({ user, onLogout }: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [live, setLive] = useState<{ status: string; text: string } | null>(null);
  const [thinking, setThinking] = useState(false);
  const [input, setInput] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(() =>
    localStorage.getItem(SESSION_KEY),
  );
  // 后端中途提问（stopped_by=ask_user）时记下 run_id，下一条消息作为回答续跑。
  const [pendingRunId, setPendingRunId] = useState<string | null>(null);
  const [workRoot, setWorkRoot] = useState("");
  const [error, setError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  const refreshWorkRoot = useCallback(() => {
    getWorkRoot()
      .then(setWorkRoot)
      .catch(() => setWorkRoot(""));
  }, []);

  useEffect(() => {
    refreshWorkRoot();
    // 从文件页切回对话页时，任务点可能刚改过，重新取一次
    window.addEventListener("focus", refreshWorkRoot);
    return () => window.removeEventListener("focus", refreshWorkRoot);
  }, [refreshWorkRoot]);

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
    setLive({ status: "正在连接…", text: "" });
    try {
      await sendAgentStream(
        text,
        sessionId,
        null,
        (e) => {
          if (e.type === "session") {
            setSessionId(String(e.session_id));
            localStorage.setItem(SESSION_KEY, String(e.session_id));
          } else if (e.type === "delta") {
            setLive((prev) => ({
              status: prev?.status ?? "正在生成…",
              text: (prev?.text ?? "") + String(e.text ?? ""),
            }));
          } else if (e.type === "done") {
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
    setError(null);
  };

  return (
    <div className="mchat">
      <header className="mchat-head">
        <button
          className="mchat-head-btn"
          onClick={() => (window.location.hash = "#/mobile/files")}
        >
          文件
        </button>
        <div className="mchat-title">
          Spark 管家<small>（{user.username}）</small>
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
          <PinIcon /> 任务点
        </span>
        <span className="mfiles-workroot-value">
          {workRoot ? `agent 将只在「${workRoot}」内改动` : "未设置（agent 默认只动笔记目录）"}
        </span>
      </div>

      <div className="mchat-scroll" ref={scrollRef}>
        {messages.length === 0 && !live && (
          <div className="mchat-welcome">
            <h3>让电脑上的 agent 干活</h3>
            <p>
              先在「文件」里选一个目录设为任务点，
              <br />
              再回到这里下指令。
            </p>
            <div className="mchat-hints">
              <span>列出当前目录里的文件</span>
              <span>把这个项目的标题改一下</span>
            </div>
          </div>
        )}

        {messages.map((m, i) => (
          <div key={i} className={`bubble-row${m.role === "user" ? " user" : ""}`}>
            <div className={`bubble${m.error ? " error" : ""}`}>
              <div className="bubble-text">
                <p>{m.content}</p>
              </div>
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
      </div>

      {error && <div className="error-banner">{error}</div>}

      <div className="mchat-composer">
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={pendingRunId ? "回答上面的问题…" : "下指令，让电脑上的 agent 干活…"}
          rows={2}
        />
        <button className="send" onClick={send} disabled={thinking || !input.trim()}>
          {thinking ? "运行中…" : "发送"}
        </button>
      </div>
    </div>
  );
}