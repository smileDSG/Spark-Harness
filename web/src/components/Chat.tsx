import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ChatMessage } from "../types";
import type { RunState, TaskLedgerView } from "../types";
import { ExpertInfo, SkillInfo } from "../api";
import { expertHint, skillHint, skillLabel } from "../labels";
import { renderMarkdown } from "../markdown";
import MessageBubble from "./MessageBubble";
import { RunLine } from "./RunLine";

interface Props {
  messages: ChatMessage[];
  thinking: boolean;
  disabled: boolean;
  onSend: (text: string) => void;
  /** 正在进行的这次运行的过程状态。 */
  run: RunState;
  /** 正在进行的这次运行的账本（后端权威步骤，可能为空）。 */
  ledger: TaskLedgerView | null;
  /** 停掉当前运行。 */
  onCancel: () => void;
  cancelling: boolean;
  /** 上一轮停在等用户回答（stopped_by=ask_user）。 */
  waiting: boolean;
  /** 技能列表与当前选中项（为空数组时隐藏选择器，保持与旧版一致）。 */
  skills: SkillInfo[];
  skillId: string | null;
  onSkillChange: (id: string) => void;
  /** 专家列表与当前选中项（null = 默认专家）。选中专家后由专家统管人设/技能。 */
  experts: ExpertInfo[];
  expertId: string | null;
  onExpertChange: (id: string | null) => void;
  onCollectKnowledge?: () => void;
}

/** 空态给的例子：都是这个助手真做得到的事，不是「你好，我能帮你写文案」那种场面话。 */
const OPENERS = [
  "我最近写了什么？",
  "把这几天的笔记整理成一份周报",
  "记一下：周三要交报告",
];

export default function Chat({
  messages, thinking, disabled, onSend, run, ledger, onCancel, cancelling, waiting,
  skills, skillId, onSkillChange, experts, expertId, onExpertChange,
  onCollectKnowledge,
}: Props) {
  const [draft, setDraft] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);
  const boxRef = useRef<HTMLTextAreaElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  // 新内容进来才贴着底走。用户往上翻历史时不要把他拽回来。
  const stick = useRef(true);
  const scrollRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (stick.current) bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, thinking, run.phase, run.steps.length]);

  // 输入框随内容长高（1→6 行），到顶了就内部滚动。
  useLayoutEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 168) + "px";
  }, [draft]);

  // 菜单点外面就收起来，避免它悬在那儿挡视线。
  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (ev: MouseEvent) => {
      if (!menuRef.current?.contains(ev.target as Node)) setMenuOpen(false);
    };
    const onEsc = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onEsc);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onEsc);
    };
  }, [menuOpen]);

  const submit = () => {
    const text = draft.trim();
    if (!text || thinking || disabled) return;
    onSend(text);
    setDraft("");
  };

  // 选中的专家（选「什么都能问」时为 null）
  const activeExpert = expertId ? experts.find((x) => x.id === expertId) ?? null : null;
  // 选了专家就以专家为准，否则看技能（「什么都能问」= general 技能，不算具体选择）
  const activeSkill =
    activeExpert || !skillId || skillId === "general"
      ? null
      : skills.find((s) => s.id === skillId) ?? null;
  // 默认专家和「什么都能问」是同一件事，别并排摆两个让人犯迷糊
  const extraExperts = experts.filter((x) => x.id !== "notes-butler");

  // 当前「帮我做」的一句话说明：普通用户不需要知道专家/技能的区别，只需要知道选了什么。
  const modeLabel = activeExpert?.name ?? (activeSkill ? skillLabel(activeSkill) : "什么都能问");
  const modeHint = activeExpert
    ? expertHint(activeExpert)
    : activeSkill
      ? skillHint(activeSkill)
      : "什么问题都可以，也可以让我动手做事";
  const hasModes = extraExperts.length > 0 || skills.some((s) => s.id !== "general");
  const lastCompletedAssistant = messages.reduce(
    (found, message, index) =>
      message.role === "assistant" && message.run?.phase === "done" ? index : found,
    -1,
  );

  return (
    <main className="chat">
      <div
        className="chat-scroll"
        ref={scrollRef}
        onScroll={() => {
          const el = scrollRef.current;
          if (!el) return;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 96;
        }}
      >
        {messages.length === 0 && !thinking && (
          <div className="welcome">
            <h2>今天想处理什么？</h2>
            <p>我会在这台电脑上帮你处理笔记和文件，你的东西不会传出去。</p>
            <ul className="openers">
              {OPENERS.map((t) => (
                <li key={t}>
                  <button type="button" onClick={() => onSend(t)} disabled={disabled}>
                    {t}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}

        {messages.map((m, i) => (
          <MessageBubble
            key={i}
            msg={m}
            onCollectKnowledge={i === lastCompletedAssistant ? onCollectKnowledge : undefined}
          />
        ))}

        {/* 正在进行的这一轮：过程线在上，正文在下 —— 和跑完之后的结构完全一致，
            所以「跑完」不会引起任何跳变。没有正文时，运行线自己就是那行字。 */}
        {thinking && (
          <>
            <RunLine run={run} ledger={ledger} />
            {run.phase === "writing" && <StreamingDraft text={run.draft ?? ""} />}
          </>
        )}

        <div ref={bottomRef} />
      </div>

      <div className="composer-wrap">
        {waiting && !thinking && (
          <div className="awaiting" role="status">
            <span className="awaiting-dot" aria-hidden />
            它有个问题要问你，在下面回答就行
          </div>
        )}

        <div className={"composer" + (thinking ? " is-busy" : "")}>
          <textarea
            ref={boxRef}
            value={draft}
            rows={1}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
            placeholder={
              disabled
                ? "还没连上，暂时不能提问"
                : waiting
                  ? "回答它上面的问题…"
                  : "说要做什么，我来帮你办"
            }
            disabled={disabled || thinking}
          />

          <div className="composer-bar">
            <div className="composer-mode" ref={menuRef}>
              <button
                type="button"
                className="mode-chip"
                onClick={() => setMenuOpen((v) => !v)}
                disabled={thinking || disabled || !hasModes}
                aria-expanded={menuOpen}
                aria-haspopup="menu"
                title={modeHint}
              >
                {modeLabel}
                {hasModes && <span className="mode-caret" aria-hidden>▾</span>}
              </button>

              {menuOpen && (
                <div className="mode-menu" role="menu">
                  <button
                    type="button"
                    role="menuitem"
                    className={"mode-option" + (!activeExpert && !activeSkill ? " active" : "")}
                    onClick={() => {
                      onExpertChange(null);
                      onSkillChange("general");
                      setMenuOpen(false);
                    }}
                  >
                    <span className="mode-option-name">什么都能问</span>
                    <span className="mode-option-hint">不限定范围，什么问题都可以</span>
                  </button>

                  {extraExperts.map((x) => (
                    <button
                      key={x.id}
                      type="button"
                      role="menuitem"
                      className={"mode-option" + (expertId === x.id ? " active" : "")}
                      onClick={() => {
                        onExpertChange(x.id);
                        setMenuOpen(false);
                      }}
                    >
                      <span className="mode-option-name">{x.name}</span>
                      <span className="mode-option-hint">{expertHint(x)}</span>
                    </button>
                  ))}

                  {skills
                    .filter((s) => s.id !== "general")
                    .map((s) => (
                      <button
                        key={s.id}
                        type="button"
                        role="menuitem"
                        className={"mode-option" + (!activeExpert && skillId === s.id ? " active" : "")}
                        onClick={() => {
                          onExpertChange(null);
                          onSkillChange(s.id);
                          setMenuOpen(false);
                        }}
                      >
                        <span className="mode-option-name">{skillLabel(s)}</span>
                        <span className="mode-option-hint">{skillHint(s)}</span>
                      </button>
                    ))}
                </div>
              )}
            </div>

            <span className="composer-hint">Enter 发送 · Shift+Enter 换行</span>

            {thinking ? (
              <button className="send stop" type="button" onClick={onCancel} disabled={cancelling}>
                <span className="stop-square" aria-hidden />
                {cancelling ? "正在停…" : "停下"}
              </button>
            ) : (
              <button
                className="send"
                type="button"
                onClick={submit}
                disabled={disabled || !draft.trim()}
                aria-label="发送"
              >
                发送
                <span className="send-arrow" aria-hidden>↑</span>
              </button>
            )}
          </div>
        </div>
      </div>
    </main>
  );
}

/** 正在流式生成的回答：用和最终一致的排版渲染，所以「写完」那一刻不会重排。 */
function StreamingDraft({ text }: { text: string }) {
  return (
    <div className="bubble-row">
      <div className="bubble">
        <div className="bubble-text">
          {renderMarkdown(text)}
          <span className="caret" aria-hidden />
        </div>
      </div>
    </div>
  );
}
