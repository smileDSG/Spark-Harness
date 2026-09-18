import { useEffect, useRef, useState } from "react";
import { ChatMessage } from "../types";
import MessageBubble from "./MessageBubble";

interface Props {
  messages: ChatMessage[];
  thinking: boolean;
  disabled: boolean;
  onSend: (text: string) => void;
  /** 流式进行中的实时状态；null 表示当前没有流式任务（回落到三点动画）。 */
  live: { status: string; text: string } | null;
}

export default function Chat({ messages, thinking, disabled, onSend, live }: Props) {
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

  return (
    <main className="chat">
      <div className="chat-scroll">
        {messages.length === 0 && !thinking && (
          <div className="welcome">
            <h2>Spark 笔记管家</h2>
            <p>完全离线运行，你的笔记数据不会离开这台电脑。</p>
            <div className="hints">
              <span>试试：帮我看看笔记目录里都有哪些文件</span>
              <span>试试：找一下计划里关于隐私的内容并总结</span>
              <span>试试：把这句话存成笔记</span>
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
              <span className="thinking-text">正在思考（可能需要调用工具，请稍候）</span>
            </div>
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      <div className="composer">
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit();
            }
          }}
          placeholder={disabled ? "模型服务未连接…" : "输入问题，Enter 发送，Shift+Enter 换行"}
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
