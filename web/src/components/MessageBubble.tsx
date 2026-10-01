import { useState } from "react";
import { fetchTrace } from "../api";
import { ChatMessage } from "../types";

const STOPPED_LABEL: Record<string, string> = {
  done: "正常完成",
  max_rounds: "达到轮数上限",
  loop_detected: "检测到卡死",
  time_budget: "时间预算",
  token_budget: "token 预算",
  error: "出错",
};

function MetaBar({ msg }: { msg: ChatMessage }) {
  if (msg.role !== "assistant" || !msg.meta) return null;
  const m = msg.meta;
  const [trace, setTrace] = useState<Record<string, unknown> | null>(null);
  const [traceError, setTraceError] = useState("");
  const [loadingTrace, setLoadingTrace] = useState(false);

  const showTrace = async () => {
    if (!m.traceId || loadingTrace) return;
    setLoadingTrace(true);
    setTraceError("");
    try {
      setTrace(await fetchTrace(m.traceId));
    } catch (cause) {
      setTraceError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoadingTrace(false);
    }
  };

  return (
    <div className="meta-bar">
      <span className="meta-chip">{m.rounds} 轮</span>
      <span className="meta-chip">{m.seconds}s</span>
      <span className="meta-chip">{m.tokens} tokens</span>
      <span className="meta-chip">{STOPPED_LABEL[m.stopped_by] ?? m.stopped_by}</span>
      {m.toolCalls.length > 0 && (
        <details className="tool-details">
          <summary>工具调用 × {m.toolCalls.length}</summary>
          {m.toolCalls.map((call, i) => (
            <div key={i} className="tool-line">
              <code>
                {call.tool}({JSON.stringify(call.args ?? {})})
              </code>
              {call.result && <div className="tool-result">{call.result}</div>}
            </div>
          ))}
        </details>
      )}
      <button className="trace-link" type="button" onClick={() => void showTrace()} disabled={loadingTrace}>
        {loadingTrace ? "加载中…" : "查看运行记录"}
      </button>
      {traceError && <div className="trace-error">{traceError}</div>}
      {trace && (
        <details className="trace-details" open>
          <summary>运行记录详情</summary>
          <pre>{JSON.stringify(trace, null, 2)}</pre>
        </details>
      )}
    </div>
  );
}

export default function MessageBubble({ msg }: { msg: ChatMessage }) {
  const [expanded, setExpanded] = useState(false);
  const isUser = msg.role === "user";
  const long = msg.content.length > 600;
  const shown = long && !expanded ? msg.content.slice(0, 600) + "…" : msg.content;

  return (
    <div className={"bubble-row" + (isUser ? " user" : "")}>
      <div className={"bubble" + (msg.error ? " error" : "")}>
        <div className="bubble-text">
          {shown.split("\n").map((line, i) => (
            <p key={i}>{line || "\u00A0"}</p>
          ))}
        </div>
        {long && (
          <button className="expand" onClick={() => setExpanded(!expanded)}>
            {expanded ? "收起" : "展开全文"}
          </button>
        )}
        <MetaBar msg={msg} />
      </div>
    </div>
  );
}
