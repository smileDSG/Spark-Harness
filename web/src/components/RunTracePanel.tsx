import { useMemo, useState } from "react";
import type { RunTrace, StreamEvent } from "../types";

/**
 * 运行过程观测面板（Wave 5 子项4）。
 *
 * 展示：Skill/version、检索来源与行号、工具状态、审批预览、未完成项。
 * 硬约束：**不展示内部 Prompt**。这里只渲染结构化观测字段，
 * 任何 system prompt / 上下文拼装内容都不会进入这个组件。
 */

const EMPTY: RunTrace = {
  skills: [],
  citations: [],
  tools: [],
  approvals: [],
  pending: [],
};

/** 从一条 SSE 事件里抽取可展示的观测增量。 */
export function reduceTrace(trace: RunTrace, e: StreamEvent): RunTrace {
  switch (e.type) {
    case "skill": {
      const id = String(e.id ?? "");
      if (!id || trace.skills.some((s) => s.id === id)) return trace;
      return { ...trace, skills: [...trace.skills, { id, version: String(e.version ?? "1") }] };
    }
    case "rag": {
      const hits = Array.isArray(e.hits) ? (e.hits as any[]) : [];
      const added = hits
        .filter((h) => h?.path)
        .map((h) => ({
          path: String(h.path),
          line: h.line,
          end_line: h.end_line,
          heading: h.heading,
        }));
      if (!added.length) return trace;
      // 去重：同一文件同一行只展示一次
      const seen = new Set(trace.citations.map((c) => `${c.path}:${c.line ?? ""}`));
      const fresh = added.filter((c) => !seen.has(`${c.path}:${c.line ?? ""}`));
      return { ...trace, citations: [...trace.citations, ...fresh] };
    }
    case "tool_start": {
      const name = String(e.name ?? "");
      if (!name || trace.tools.some((t) => t.name === name && t.status === "running")) {
        return trace;
      }
      return {
        ...trace,
        tools: [...trace.tools, { name, status: "running" }],
      };
    }
    case "tool_result": {
      const name = String(e.name ?? "");
      const ok = e.ok !== false;
      const idx = trace.tools.findIndex((t) => t.name === name && t.status === "running");
      if (idx >= 0) {
        const tools = [...trace.tools];
        tools[idx] = { name, status: ok ? "ok" : "failed", preview: String(e.preview ?? "") };
        return { ...trace, tools };
      }
      return {
        ...trace,
        tools: [...trace.tools, { name, status: ok ? "ok" : "failed", preview: String(e.preview ?? "") }],
      };
    }
    case "ask": {
      // 审批预览 / 未完成项：只展示给用户看的问题文案。
      const question = String(e.question ?? "");
      if (!question) return trace;
      const isApproval = e.input_kind === "tool_approval" || e.trigger === "tool_approval";
      if (isApproval) {
        if (trace.approvals.some((a) => a.question === question)) return trace;
        return { ...trace, approvals: [...trace.approvals, { question }] };
      }
      if (trace.pending.includes(question)) return trace;
      return { ...trace, pending: [...trace.pending, question] };
    }
    default:
      return trace;
  }
}

export function RunTracePanel({ trace }: { trace: RunTrace }) {
  const [open, setOpen] = useState(false);
  const hasAny = useMemo(
    () =>
      trace.skills.length > 0 ||
      trace.citations.length > 0 ||
      trace.tools.length > 0 ||
      trace.approvals.length > 0 ||
      trace.pending.length > 0,
    [trace],
  );
  if (!hasAny) return null;

  return (
    <div className="runtrace">
      <button className="runtrace-toggle" onClick={() => setOpen((v) => !v)}>
        {open ? "收起过程" : "查看过程"}
        <span className="runtrace-badge">
          {[
            trace.skills.length && `${trace.skills.length} 技能`,
            trace.citations.length && `${trace.citations.length} 引用`,
            trace.tools.length && `${trace.tools.length} 工具`,
            trace.approvals.length && `${trace.approvals.length} 待审批`,
            trace.pending.length && `${trace.pending.length} 待补充`,
          ]
            .filter(Boolean)
            .join(" · ")}
        </span>
      </button>

      {open && (
        <div className="runtrace-body">
          {trace.skills.length > 0 && (
            <section>
              <h4>技能</h4>
              <ul>
                {trace.skills.map((s) => (
                  <li key={s.id}>
                    <code>{s.id}</code>
                    <span className="runtrace-ver">v{s.version}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {trace.citations.length > 0 && (
            <section>
              <h4>检索来源</h4>
              <ul>
                {trace.citations.map((c, i) => (
                  <li key={`${c.path}:${c.line ?? i}`}>
                    <code>{c.path}</code>
                    {c.line ? <span className="runtrace-line">第 {c.line} 行</span> : null}
                    {c.heading ? <span className="runtrace-heading">{c.heading}</span> : null}
                  </li>
                ))}
              </ul>
            </section>
          )}

          {trace.tools.length > 0 && (
            <section>
              <h4>工具状态</h4>
              <ul>
                {trace.tools.map((t, i) => (
                  <li key={`${t.name}:${i}`} className={`runtrace-tool-${t.status}`}>
                    <code>{t.name}</code>
                    <span className="runtrace-tool-status">
                      {t.status === "running" ? "执行中" : t.status === "ok" ? "完成" : "失败"}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {trace.approvals.length > 0 && (
            <section>
              <h4>待审批</h4>
              <ul>
                {trace.approvals.map((a, i) => (
                  <li key={i}>{a.question}</li>
                ))}
              </ul>
            </section>
          )}

          {trace.pending.length > 0 && (
            <section>
              <h4>未完成项</h4>
              <ul>
                {trace.pending.map((p, i) => (
                  <li key={i}>{p}</li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}
    </div>
  );
}

export { EMPTY as EMPTY_TRACE };
