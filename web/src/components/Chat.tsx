import { useEffect, useRef, useState } from "react";
import { ChatMessage } from "../types";
import { ExpertInfo, SkillInfo } from "../api";
import { expertHint, skillHint, skillLabel } from "../labels";
import MessageBubble from "./MessageBubble";

interface Props {
  messages: ChatMessage[];
  thinking: boolean;
  disabled: boolean;
  onSend: (text: string) => void;
  /** 流式进行中的实时状态；null 表示当前没有流式任务（回落到三点动画）。 */
  live: { status: string; text: string } | null;
  /** 技能列表与当前选中项（为空数组时隐藏选择器，保持与旧版一致）。 */
  skills: SkillInfo[];
  skillId: string | null;
  onSkillChange: (id: string) => void;
  /** 专家列表与当前选中项（null = 默认专家）。选中专家后由专家统管人设/技能。 */
  experts: ExpertInfo[];
  expertId: string | null;
  onExpertChange: (id: string | null) => void;
}

export default function Chat({
  messages, thinking, disabled, onSend, live, skills, skillId, onSkillChange,
  experts, expertId, onExpertChange,
}: Props) {
  const [draft, setDraft] = useState("");
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, thinking, live]);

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

  return (
    <main className="chat">
      <div className="chat-scroll">
        {messages.length === 0 && !thinking && (
          <div className="welcome">
            <h2>有什么想让我帮忙的？</h2>
            <p>我会在这台电脑上帮你处理笔记和文件，你的东西不会传出去。</p>
            <div className="hints">
              {["我最近写了什么？", "帮我把上次那个想法整理一下", "记一下：周三要交报告", "这段笔记帮我总结个重点"].map((t) => (
                <span key={t} role="button" tabIndex={0}
                  onClick={() => onSend(t)}
                  onKeyDown={(e) => { if (e.key === "Enter") onSend(t); }}>
                  {t}
                </span>
              ))}
            </div>
          </div>
        )}

        {messages.map((m, i) => (
          <MessageBubble key={i} msg={m} />
        ))}

        {thinking && live && (
          <div className="bubble-row">
            <div className="bubble live">
              <div className="live-status">{live.status}</div>
              {live.text && <div className="live-text">{live.text}</div>}
            </div>
          </div>
        )}

        {thinking && !live && (
          <div className="bubble-row">
            <div className="bubble thinking">
              <span className="dot" /> <span className="dot" /> <span className="dot" />
              <span className="thinking-text">让我想想…</span>
            </div>
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      <div className="composer">
        {/* 一条「帮我做什么」：普通用户不需要知道专家/技能的区别 */}
        {(extraExperts.length > 0 || skills.length > 0) && (
          <div className="helper-bar" role="group" aria-label="选择要做的事">
            <span className="bar-label">帮我做</span>

            <button
              type="button"
              title="什么都可以问"
              className={"helper-chip" + (expertId === null && skillId === null ? " active" : "")}
              onClick={() => { onExpertChange(null); onSkillChange("general"); }}
              disabled={thinking || disabled}
            >
              什么都能问
            </button>

            {extraExperts.map((x) => (
              <button
                key={x.id}
                type="button"
                title={expertHint(x)}
                className={"helper-chip" + (expertId === x.id ? " active" : "")}
                onClick={() => onExpertChange(x.id)}
                disabled={thinking || disabled}
              >
                {x.name}
              </button>
            ))}

            {skills
              .filter((s) => s.id !== "general")
              .map((s) => (
                <button
                  key={s.id}
                  type="button"
                  title={skillHint(s)}
                  className={"helper-chip" + (!activeExpert && skillId === s.id ? " active" : "")}
                  onClick={() => { onExpertChange(null); onSkillChange(s.id); }}
                  disabled={thinking || disabled}
                >
                  {skillLabel(s)}
                </button>
              ))}
          </div>
        )}

        {/* 只有选了具体某项才给说明；「什么都能问」不用解释自己 */}
        {activeSkill && !activeExpert && (
          <div className="helper-note">
            「{skillLabel(activeSkill)}」：{skillHint(activeSkill)}
          </div>
        )}

        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit();
            }
          }}
          placeholder={disabled ? "还没连上，暂时不能提问" : "说点什么…（Enter 发送，Shift+Enter 换行）"}
          rows={2}
          disabled={disabled || thinking}
        />
        <button className="send" onClick={submit} disabled={disabled || thinking || !draft.trim()}>
          发送
        </button>
      </div>
    </main>
  );
}
