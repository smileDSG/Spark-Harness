import { useEffect, useState } from "react";
import type { RunState, RunStep, StreamEvent, TaskLedgerView } from "../types";

/**
 * 运行线 —— 一次 agent 运行的过程，压成一条可展开的时间线。
 *
 * 为什么要有它：agent 干活时用户最难受的不是慢，是看不见。
 * 之前的过程提示是一行不断被覆写的文字（「调用 read_file…」→「read_file 完成」），
 * 跑完再把所有东西倒进一个 <details> 里。结果是——
 *   跑的时候不知道它在干嘛，跑完了不知道它干过嘛。
 *
 * 这里的取舍：**过程默认只占一行，结果才占正文。**
 * 折叠态始终有一句话在动（正在做什么 + 已经多久）；
 * 展开态是一条带耗时、带结果的纵向时间线；
 * 失败的那一步永远自动展开，不会藏在折叠里。
 *
 * 事件契约与后端 agent_loop 的 emit 一一对应，桌面端和移动端共用同一份
 * 归约逻辑（reduceRun），避免两端各自演化出不同的过程语义。
 */

/* ---------- 工具名 → 人话 ---------- */

function clip(raw: unknown, n = 28): string {
  const t = String(raw ?? "").replace(/\s+/g, " ").trim();
  return t.length > n ? t.slice(0, n - 1) + "…" : t;
}

/** 路径只留最后两段，避免长绝对路径把这一行撑爆。 */
function shortPath(v: unknown): string {
  const s = String(v ?? "").trim();
  if (!s) return "";
  const parts = s.split(/[\\/]/).filter(Boolean);
  return parts.length <= 2 ? s : "…/" + parts.slice(-2).join("/");
}

/** 工具名 → 主动语态的动词短语。界面说什么，用户就看到什么。 */
const TOOL_VERBS: Record<string, (a: Record<string, unknown>) => string> = {
  list_files: (a) => (a.dir ? `看看 ${shortPath(a.dir)} 里有什么` : "看看笔记目录里有什么"),
  read_file: (a) => `读 ${shortPath(a.path)}`,
  glob_files: (a) => `找文件 ${clip(a.pattern, 20)}`,
  search_files: (a) => `搜「${clip(a.keyword, 18)}」`,
  rag_search: (a) => `翻资料：${clip(a.query, 18)}`,
  write_note: (a) => `新建笔记《${clip(a.title, 18)}》`,
  edit_file: (a) => `改 ${shortPath(a.path)}`,
  append_file: (a) => `往 ${shortPath(a.path)} 补一段`,
  run_python: (a) => `跑脚本 ${shortPath(a.script_path) || "一段代码"}`,
};

function toolLabel(name: string, args: unknown): string {
  const a = (args && typeof args === "object" ? args : {}) as Record<string, unknown>;
  const fn = TOOL_VERBS[name];
  return fn ? fn(a) : `用了 ${name}`;
}

/* ---------- 状态归约 ---------- */

export const EMPTY_RUN: RunState = {
  phase: "idle",
  steps: [],
  startedAt: null,
  endedAt: null,
};

/** 新起一次运行。stepSeq 只在模块内存活，够用且不影响可测性。 */
export function startRun(now: number): RunState {
  return { phase: "connecting", steps: [], startedAt: now, endedAt: null };
}

let stepSeq = 0;

/** 把一条 SSE 事件并进运行线状态。纯函数，两端共用。 */
export function reduceRun(prev: RunState, e: StreamEvent, now: number): RunState {
  switch (e.type) {
    case "plan": {
      const steps = Array.isArray(e.steps) ? (e.steps as string[]) : [];
      return push(prev, {
        kind: "plan",
        label: steps.length ? `打算分 ${steps.length} 步来做` : "先理一下思路",
        detail: steps.length ? steps.join(" → ") : undefined,
        status: "ok",
      }, now);
    }
    case "replan": {
      const steps = Array.isArray(e.steps) ? (e.steps as string[]) : [];
      return push(prev, {
        kind: "plan",
        label: "发现原计划不够，补了新的步骤",
        detail: steps.length ? steps.join(" → ") : undefined,
        status: "ok",
      }, now);
    }
    case "action": {
      // 「这一步为什么这么做」记成一句会不断被替换的旁白，不累积成噪音。
      const action = String(e.action ?? "");
      return {
        ...prev,
        phase: action === "answer" ? "writing" : prev.phase === "idle" ? "thinking" : prev.phase,
        note: e.reason ? clip(e.reason, 64) : prev.note,
      };
    }
    case "tool_start":
      return push({ ...prev, phase: "acting" }, {
        kind: "tool",
        label: toolLabel(String(e.name ?? ""), e.args),
        tool: String(e.name ?? ""),
        callId: e.action_id !== undefined ? String(e.action_id) : undefined,
        status: "running",
      }, now);
    case "tool_result": {
      const name = String(e.name ?? "");
      const callId = e.action_id !== undefined ? String(e.action_id) : undefined;
      const detail = String(e.preview ?? "").trim();
      const ms = Number.isFinite(Number(e.duration_seconds))
        ? Number(e.duration_seconds) * 1000
        : undefined;
      const patch: Partial<RunStep> = {
        status: e.ok === false ? "failed" : "ok",
        detail: detail || undefined,
        ms,
      };
      // 优先按 action_id 配对（并行工具也能对上）；退了就找最后一条同名还在跑的。
      const target =
        (callId && prev.steps.find((s) => s.status === "running" && s.callId === callId)) ||
        [...prev.steps].reverse().find((s) => s.status === "running" && s.kind === "tool" && s.tool === name);

      if (!target) {
        return push({ ...prev, phase: "thinking" }, {
          kind: "tool", label: `用了 ${name}`, tool: name, ...patch, status: patch.status!,
        }, now);
      }
      return {
        ...prev,
        phase: "thinking",
        steps: prev.steps.map((s) => (s.key === target.key ? { ...s, ...patch } : s)),
      };
    }
    case "reflect":
      return push(prev, {
        kind: "thought",
        label: e.verdict === "enough" ? "看了看手头的信息，够了" : "信息还不够，再找一步",
        status: "ok",
      }, now);
    case "rag": {
      // 出处是信任的地基：答案边上能点到原文，用户才敢用。
      const hits = Array.isArray(e.hits) ? (e.hits as Record<string, unknown>[]) : [];
      const seen = new Set((prev.citations ?? []).map((c) => `${c.path}:${c.line ?? ""}`));
      const fresh: { path: string; line?: number }[] = [];
      for (const h of hits) {
        const path = String(h?.path ?? "").trim();
        if (!path || h?.line === undefined) continue;
        const key = `${path}:${h.line}`;
        if (seen.has(key)) continue;
        seen.add(key);
        fresh.push({ path, line: Number(h.line) });
      }
      if (!fresh.length) return prev;
      return { ...prev, citations: [...(prev.citations ?? []), ...fresh] };
    }
    case "delta":
      return prev.phase === "writing" ? prev : { ...prev, phase: "writing" };
    case "ask":
      return { ...prev, phase: "waiting", note: String(e.question ?? "").trim() || prev.note };
    case "error":
      return { ...prev, phase: "failed", endedAt: now, note: String(e.message ?? "出错了") };
    case "done": {
      // done 是权威帧：phase 由 stopped_by 决定，耗时/token 以它为准。
      const stopped = String(e.stopped_by ?? "done");
      const phase: RunState["phase"] =
        stopped === "ask_user" ? "waiting"
        : stopped === "cancelled" ? "stopped"
        : stopped === "error" ? "failed"
        : "done";
      return {
        ...prev,
        phase,
        stoppedBy: stopped,
        endedAt: now,
        // trace_id 只有 done 帧带，前端要拿它去取运行记录，所以就在这儿存一次。
        traceId: e.trace_id !== undefined ? String(e.trace_id) : prev.traceId,
        rounds: Number(e.rounds ?? prev.rounds ?? 0),
        seconds: Number(e.seconds ?? prev.seconds ?? 0),
        tokens: Number(e.tokens ?? prev.tokens ?? 0),
      };
    }
    default:
      return prev;
  }
}

function push(prev: RunState, step: Omit<RunStep, "key">, now: number): RunState {
  return {
    ...prev,
    phase: prev.phase === "connecting" ? "thinking" : prev.phase,
    startedAt: prev.startedAt ?? now,
    endedAt: null,
    steps: [...prev.steps, { ...step, key: `s${++stepSeq}` }],
  };
}

/* ---------- 展示 ---------- */

const ACTIVE: RunState["phase"][] = ["connecting", "thinking", "acting", "writing"];

/** 一句话说清「现在到哪了」。折叠态就靠它，所以每个字都要有用。 */
export function runSummary(run: RunState, elapsed: number): string {
  const running = run.steps.find((s) => s.status === "running");
  switch (run.phase) {
    case "connecting":
      return "正在连上助手";
    case "acting":
      return running ? running.label + "…" : "正在动手";
    case "thinking":
      return run.note ? `在想：${run.note}` : "在想下一步";
    case "writing":
      return "正在写回答";
    case "waiting":
      return "停下来等你回答了";
    case "stopped":
      return "你把它停下了";
    case "failed":
      return "中途出错了";
    case "done": {
      const n = run.steps.length;
      const secs = run.seconds ?? elapsed / 1000;
      return n > 0 ? `跑了 ${n} 步 · ${secs.toFixed(1)} 秒` : `用了 ${secs.toFixed(1)} 秒`;
    }
    default:
      return "";
  }
}

function fmtSecs(ms?: number): string {
  if (ms === undefined || !Number.isFinite(ms)) return "";
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`;
}

/**
 * 没跑完全程时，如实说清楚为什么停 —— 但用界面口吻，不用错误码。
 * 到上限 ≠ 出错：把限制讲明白，用户才知道该怎么接着问。
 */
const STOP_NOTES: Record<string, string> = {
  max_rounds: "到步数上限就停了，下面这段可能只说了一半。接着问一句，它能继续。",
  loop_detected: "它发现自己绕回原处了，主动停下，免得白费时间。",
  time_budget: "时间到了，先把它目前想清楚的给你。",
  token_budget: "这次能用的量用完了，先给你目前的结果。",
  approval_denied: "有一步没被允许执行，它绕开那步继续做了。",
  checkpoint_conflict: "这次运行和另一次撞上了，已经停下。",
  lease_lost: "这次运行的租约丢了，已经停下。",
};

const STEP_STATE: Record<RunStep["status"], string> = {
  running: "进行中",
  ok: "完成",
  failed: "失败",
};

export function RunLine({ run, ledger }: { run: RunState; ledger?: TaskLedgerView | null }) {
  const [now, setNow] = useState(() => Date.now());
  const [open, setOpen] = useState(false);

  // 只有跑到一半才需要走表；结束时立刻停，不留一个空转的定时器。
  const active = ACTIVE.includes(run.phase);
  useEffect(() => {
    if (!active) return;
    const t = window.setInterval(() => setNow(Date.now()), 400);
    return () => window.clearInterval(t);
  }, [active]);

  // 失败的那一步必须在明面上：用户可以不管过程，但不能不知道哪一步塌了。
  const failed = run.steps.some((s) => s.status === "failed");
  useEffect(() => {
    if (failed) setOpen(true);
  }, [failed]);

  const ledgerSteps = ledger?.steps ?? [];
  const citations = run.citations ?? [];
  const hasBody = run.steps.length > 0 || ledgerSteps.length > 0 || citations.length > 0;
  // 一次纯问答（没调任何工具）不该在界面上留痕 —— 安静是默认。
  if (run.phase === "idle" || (!hasBody && !active)) return null;

  const elapsed = run.startedAt ? (run.endedAt ?? now) - run.startedAt : 0;
  const ledgerDone = ledgerSteps.filter((s) => s.status === "done").length;

  // 「为什么停」这件事必须一直在明面上 —— 它不是过程细节，是用户要接的下一步。
  const notice =
    run.phase === "stopped"
      ? "你把它停下了，没有接着做。"
      : STOP_NOTES[run.stoppedBy ?? ""] ?? "";

  return (
    <section className={"run run-" + run.phase} aria-label="助手的工作过程">
      <button
        type="button"
        className="run-head"
        onClick={() => hasBody && setOpen((v) => !v)}
        aria-expanded={hasBody ? open : undefined}
        disabled={!hasBody}
      >
        <span className="run-pip" aria-hidden />
        <span className="run-summary">{runSummary(run, elapsed)}</span>
        {ledgerSteps.length > 0 && run.phase !== "done" && (
          <span className="run-count">{ledgerDone}/{ledgerSteps.length} 步</span>
        )}
        {citations.length > 0 && (
          <span className="run-count run-cite-count">翻了 {citations.length} 处资料</span>
        )}
        {active && <span className="run-elapsed">{fmtSecs(elapsed)}</span>}
        {hasBody && <span className={"run-caret" + (open ? " open" : "")} aria-hidden>▾</span>}
      </button>

      {notice && <p className={"run-notice" + (run.phase === "failed" ? " is-bad" : "")}>{notice}</p>}

      {open && hasBody && (
        <div className="run-body">
          {/* 后端账本只以「第 n 步折叠态计数」的形式出现。
              它的步骤明细（只有 id 和状态，没有内容）和下面这条真实时间线说的是
              同一件事，两份并排只会让人在两个列表里找同一个答案。 */}
          <ol className="run-steps">
            {run.steps.map((s, i) => (
              <li key={s.key} className={"run-step is-" + s.status + " kind-" + s.kind}>
                <span className="run-step-no">{i + 1}</span>
                <div className="run-step-main">
                  <span className="run-step-label">
                    {s.label}
                    <span className="run-step-state">{STEP_STATE[s.status]}</span>
                  </span>
                  {s.detail && <div className="run-step-detail">{clip(s.detail, 180)}</div>}
                </div>
                <span className="run-step-time">{fmtSecs(s.ms)}</span>
              </li>
            ))}
          </ol>

          {citations.length > 0 && (
            <div className="run-cites">
              <div className="run-cites-head">翻到的资料</div>
              <ul>
                {citations.map((c, i) => (
                  <li key={`${c.path}:${c.line ?? i}`}>
                    <code>{c.path}</code>
                    {c.line !== undefined && <span className="run-cite-line">第 {c.line} 行</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {(run.rounds !== undefined || run.tokens !== undefined || ledger?.evidence_count !== undefined) && (
            <div className="run-foot">
              {run.rounds !== undefined && <span>{run.rounds} 轮</span>}
              {run.tokens !== undefined && <span>{run.tokens} tokens</span>}
              {ledger?.evidence_count !== undefined && <span>证据 {ledger.evidence_count}</span>}
              {!!ledger?.error_count && <span className="run-foot-bad">错误 {ledger.error_count}</span>}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
