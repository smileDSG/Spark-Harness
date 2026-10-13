import { useState } from "react";
import { fetchTrace } from "../api";
import { ChatMessage } from "../types";
import { renderMarkdown } from "../markdown";
import { RunLine } from "./RunLine";

/**
 * 一条消息。
 *
 * 结构上只有两种东西：
 *   1. 它是怎么来的（RunLine，可折叠，默认一行）
 *   2. 它说了什么（正文，无容器，按文档排版）
 *
 * 以前这里还挂着一排彩色小胶囊（轮数 / 秒 / tokens / 状态）和一份工具调用清单，
 * 那些是给开发者看的东西，现在都收进运行线，点开才有。
 */
export default function MessageBubble({
  msg,
  onCollectKnowledge,
}: {
  msg: ChatMessage;
  onCollectKnowledge?: () => void;
}) {
  const isUser = msg.role === "user";
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(msg.content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      /* 剪贴板被浏览器挡住就静默算了，不值得为它弹一个错误 */
    }
  };

  return (
    <div className={"bubble-row" + (isUser ? " user" : "")}>
      <div className={"bubble" + (msg.error ? " error" : "")}>
        {!isUser && msg.run && <RunLine run={msg.run} ledger={msg.ledger} />}
        <div className="bubble-text">{renderMarkdown(msg.content)}</div>
        {!isUser && !msg.error && msg.content.trim() !== "" && (
          <div className="bubble-actions">
            <button type="button" className="bubble-act" onClick={() => void copy()}>
              {copied ? "已复制" : "复制"}
            </button>
            {onCollectKnowledge && (
              <button type="button" className="bubble-act" onClick={onCollectKnowledge}>
                整理为项目知识
              </button>
            )}
            {msg.run?.traceId && <TraceLink traceId={msg.run.traceId} />}
          </div>
        )}
      </div>
    </div>
  );
}

/** 运行记录的原始 JSON。只有主动点开才加载，不占正常阅读的一丝注意力。 */
function TraceLink({ traceId }: { traceId: string }) {
  const [trace, setTrace] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const load = async () => {
    if (trace || loading) {
      setTrace(null);
      return;
    }
    setLoading(true);
    setError("");
    try {
      setTrace(await fetchTrace(traceId));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <button type="button" className="bubble-act" onClick={() => void load()} disabled={loading}>
        {loading ? "正在读…" : trace ? "收起运行记录" : "运行记录"}
      </button>
      {error && <span className="bubble-act-error">{error}</span>}
      {trace && (
        <pre className="trace-json">{JSON.stringify(trace, null, 2)}</pre>
      )}
    </>
  );
}
