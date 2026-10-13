import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  AuthUser,
  ExpertInfo,
  SkillInfo,
  cancelRun,
  fetchExperts,
  fetchSessionMessages,
  fetchSessionTaskLedger,
  fetchSkills,
  getWorkRoot,
  sendAgentStream,
} from "../api";
import type { ChatMessage, RunState, StreamEvent, TaskLedgerView } from "../types";
import { expertHint, skillHint, skillLabel } from "../labels";
import { mergeTaskLedgerEvent } from "./TaskLedgerPanel";
import { renderMarkdown } from "../markdown";
import { EMPTY_RUN, RunLine, reduceRun, startRun } from "./RunLine";

const SESSION_KEY = "spark_mobile_session";

interface Props {
  user: AuthUser;
  onLogout: () => void;
}

const OPENERS = ["看看这个文件夹里有什么", "把这个文件夹里的笔记整理一下"];

/**
 * 移动端对话页 —— 手机下发任务，电脑上的 agent 执行。
 *
 * 它本身不含任何执行逻辑：把输入交给 sendAgentStream，后端在电脑上跑 agent_loop，
 * 结果用 SSE 推回来。事件契约与桌面端完全一致，过程展示也走同一个 RunLine，
 * 所以两端不会各自演化出两套「它在干什么」的说法。
 *
 * 会话 id 存 localStorage：刷新或切去文件页再回来，续的还是同一个会话。
 */
export default function MobileChat({ user, onLogout }: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [run, setRun] = useState<RunState>(EMPTY_RUN);
  const [thinking, setThinking] = useState(false);
  const [input, setInput] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(() =>
    localStorage.getItem(SESSION_KEY),
  );
  // 后端中途提问（stopped_by=ask_user）时记下 run_id，下一条消息作为回答续跑。
  const [pendingRunId, setPendingRunId] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [workRoot, setWorkRoot] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [skillId, setSkillId] = useState<string | null>(null);
  const [experts, setExperts] = useState<ExpertInfo[]>([]);
  const [expertId, setExpertId] = useState<string | null>(null);
  const [taskLedger, setTaskLedger] = useState<TaskLedgerView | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [modeOpen, setModeOpen] = useState(false);

  const scrollRef = useRef<HTMLDivElement>(null);
  const boxRef = useRef<HTMLTextAreaElement>(null);
  const stick = useRef(true);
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

  const refreshWorkRoot = useCallback(() => {
    getWorkRoot().then(setWorkRoot).catch(() => setWorkRoot(""));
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
    // 刷新/切页回来：账本最后一次快照从会话接口恢复（失败就当没有）
    fetchSessionTaskLedger(sid).then(setTaskLedger).catch(() => setTaskLedger(null));
  }, []);

  // 只有本来就在底部时才自动跟随；用户往上翻历史时别把他拽回来。
  useEffect(() => {
    const el = scrollRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [messages, run.phase, run.steps.length, run.draft]);

  // 输入框随内容长高（1→4 行）——手机上留给对话的高度更值钱。
  useLayoutEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 116) + "px";
  }, [input]);

  const activeExpert = expertId ? experts.find((x) => x.id === expertId) ?? null : null;
  const activeSkill =
    activeExpert || !skillId || skillId === "general"
      ? null
      : skills.find((s) => s.id === skillId) ?? null;
  const extraExperts = experts.filter((x) => x.id !== "notes-butler");
  const modeLabel = activeExpert?.name ?? (activeSkill ? skillLabel(activeSkill) : "什么都能问");

  const send = async () => {
    const text = input.trim();
    if (!text || thinking) return;
    const resumeRunId = pendingRunId;
    setInput("");
    setError(null);
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setThinking(true);
    setCancelling(false);
    putLedger(null);
    runIdRef.current = null;
    putRun(startRun(Date.now()));
    stick.current = true;

    try {
      await sendAgentStream(
        text,
        sessionId,
        expertId ? null : skillId,
        (e) => {
          if (e.run_id && !runIdRef.current) runIdRef.current = String(e.run_id);

          if (e.type === "session") {
            setSessionId(String(e.session_id));
            localStorage.setItem(SESSION_KEY, String(e.session_id));
          } else if (e.type === "task_ledger" || e.type === "task_ledger_changed") {
            putLedger(mergeTaskLedgerEvent(ledgerRef.current, e));
          } else if (e.type === "delta") {
            putRun({ ...runRef.current, phase: "writing", draft: (runRef.current.draft ?? "") + String(e.text ?? "") });
          } else if (e.type === "done") {
            const ledgerEvents = Array.isArray(e.run_events)
              ? e.run_events.filter((ev: StreamEvent) => ev.type === "task_ledger_changed")
              : [];
            const latestLedgerEvent = ledgerEvents[ledgerEvents.length - 1];
            if (latestLedgerEvent) putLedger(mergeTaskLedgerEvent(ledgerRef.current, latestLedgerEvent));

            setPendingRunId(
              e.stopped_by === "ask_user" && e.run_id ? String(e.run_id) : null,
            );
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

  const newChat = () => {
    localStorage.removeItem(SESSION_KEY);
    setSessionId(null);
    setPendingRunId(null);
    setMessages([]);
    putLedger(null);
    putRun(EMPTY_RUN);
    setError(null);
    setMenuOpen(false);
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
        <div className="mchat-title">Spark 助手</div>
        <div className="mchat-menu-wrap">
          <button
            className="mchat-head-btn"
            onClick={() => setMenuOpen((v) => !v)}
            aria-expanded={menuOpen}
            aria-label="更多"
          >
            ···
          </button>
          {menuOpen && (
            <>
              <button className="mchat-menu-scrim" aria-label="关闭" onClick={() => setMenuOpen(false)} />
              <div className="mchat-menu" role="menu">
                <div className="mchat-menu-who">{user.username}</div>
                <button type="button" role="menuitem" onClick={newChat}>开始新对话</button>
                <button type="button" role="menuitem" onClick={onLogout}>退出登录</button>
              </div>
            </>
          )}
        </div>
      </header>

      <div className="mfiles-workroot">
        <span className="mfiles-workroot-label">
          <PinIcon /> 处理范围
        </span>
        <span className="mfiles-workroot-value">
          {workRoot ? `只会在「${workRoot}」里改动` : "未设置（默认只动你的笔记）"}
        </span>
      </div>

      <div
        className="mchat-scroll"
        ref={scrollRef}
        onScroll={() => {
          const el = scrollRef.current;
          if (!el) return;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
      >
        {messages.length === 0 && !thinking && (
          <div className="mchat-welcome">
            <h3>让电脑上的助手干活</h3>
            <p>先在「文件」里选一个文件夹作为处理范围，再回到这里下指令。</p>
            <ul className="openers">
              {OPENERS.map((t) => (
                <li key={t}>
                  <button type="button" onClick={() => { setInput(t); }}>{t}</button>
                </li>
              ))}
            </ul>
          </div>
        )}

        {messages.map((m, i) => (
          <div key={i} className={`bubble-row${m.role === "user" ? " user" : ""}`}>
            <div className={`bubble${m.error ? " error" : ""}`}>
              {m.role === "assistant" && m.run && <RunLine run={m.run} ledger={m.ledger} />}
              <div className="bubble-text">{renderMarkdown(m.content)}</div>
            </div>
          </div>
        ))}

        {/* 正在进行的这一轮：结构和跑完之后完全一致，所以「跑完」不引起跳变 */}
        {thinking && (
          <>
            <RunLine run={run} ledger={taskLedger} />
            {run.phase === "writing" && run.draft ? (
              <div className="bubble-row">
                <div className="bubble">
                  <div className="bubble-text">
                    {renderMarkdown(run.draft)}
                    <span className="caret" aria-hidden />
                  </div>
                </div>
              </div>
            ) : null}
          </>
        )}
      </div>

      <div className="mchat-composer-wrap">
        {error && <div className="error-banner">{error}</div>}
        {pendingRunId && !thinking && (
          <div className="awaiting" role="status">
            <span className="awaiting-dot" aria-hidden />
            它有个问题要问你，在下面回答就行
          </div>
        )}

        <div className={"composer" + (thinking ? " is-busy" : "")}>
          <textarea
            ref={boxRef}
            value={input}
            rows={1}
            onChange={(e) => setInput(e.target.value)}
            placeholder={
              pendingRunId ? "回答它上面的问题…" : "说要做什么，我来帮你办"
            }
            disabled={thinking}
          />
          <div className="composer-bar">
            <div className="composer-mode">
              <button
                type="button"
                className="mode-chip"
                onClick={() => setModeOpen((v) => !v)}
                disabled={thinking}
                aria-expanded={modeOpen}
                title={activeExpert ? expertHint(activeExpert) : activeSkill ? skillHint(activeSkill) : "什么问题都可以"}
              >
                {modeLabel}
                <span className="mode-caret" aria-hidden>▾</span>
              </button>
              {modeOpen && (
                <>
                  <button className="mode-scrim" aria-label="关闭" onClick={() => setModeOpen(false)} />
                  <div className="mode-menu" role="menu">
                    <button
                      type="button" role="menuitem"
                      className={"mode-option" + (!activeExpert && !activeSkill ? " active" : "")}
                      onClick={() => { setExpertId(null); setSkillId("general"); setModeOpen(false); }}
                    >
                      <span className="mode-option-name">什么都能问</span>
                      <span className="mode-option-hint">不限定范围，什么问题都可以</span>
                    </button>
                    {extraExperts.map((x) => (
                      <button
                        key={x.id} type="button" role="menuitem"
                        className={"mode-option" + (expertId === x.id ? " active" : "")}
                        onClick={() => { setExpertId(x.id); setModeOpen(false); }}
                      >
                        <span className="mode-option-name">{x.name}</span>
                        <span className="mode-option-hint">{expertHint(x)}</span>
                      </button>
                    ))}
                    {skills.filter((s) => s.id !== "general").map((s) => (
                      <button
                        key={s.id} type="button" role="menuitem"
                        className={"mode-option" + (!activeExpert && skillId === s.id ? " active" : "")}
                        onClick={() => { setExpertId(null); setSkillId(s.id); setModeOpen(false); }}
                      >
                        <span className="mode-option-name">{skillLabel(s)}</span>
                        <span className="mode-option-hint">{skillHint(s)}</span>
                      </button>
                    ))}
                    <button
                      type="button" role="menuitem" className="mode-option"
                      onClick={() => { setModeOpen(false); window.location.hash = "#/experts"; }}
                    >
                      <span className="mode-option-name">装更多能力</span>
                      <span className="mode-option-hint">去扩展能力页看看还能交给谁</span>
                    </button>
                  </div>
                </>
              )}
            </div>

            {thinking ? (
              <button className="send stop" type="button" onClick={stop} disabled={cancelling}>
                <span className="stop-square" aria-hidden />
                {cancelling ? "正在停…" : "停下"}
              </button>
            ) : (
              <button className="send" type="button" onClick={send} disabled={!input.trim()}>
                发送
                <span className="send-arrow" aria-hidden>↑</span>
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function PinIcon() {
  return (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden>
      <path d="M16 3l5 5-3 1-3 3 1 5-2 2-4-4-3 3-1-1 3-2" />
      <path d="M3 16l3 3" />
    </svg>
  );
}
