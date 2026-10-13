import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "../src/styles.css";
import Chat from "./components/Chat";
import { EMPTY_RUN, RunLine, reduceRun, startRun } from "./components/RunLine";
import { renderMarkdown } from "./markdown";

/** 预览页自己带一个图钉，免得为了截图去动组件。 */
function PinIcon() {
  return (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden>
      <path d="M16 3l5 5-3 1-3 3 1 5-2 2-4-4-3 3-1-1 3-2" />
      <path d="M3 16l3 3" />
    </svg>
  );
}
import type { ChatMessage, RunState, StreamEvent, TaskLedgerView } from "./types";

/**
 * 设计自审用的临时预览页（不进正式路由，构建后即删）。
 * 用法：npm run dev 之后打开 /preview.html?s=empty&expand=1
 * 只渲染 ?s= 指定的场景；&expand=1 会把所有运行线自动点开。
 */

const NOW = Date.now();

function play(events: StreamEvent[]): RunState {
  let run = startRun(NOW - 9000);
  for (const e of events) run = reduceRun(run, e, NOW - 6000);
  return run;
}

const LEDGER: TaskLedgerView = {
  task_id: "t1",
  status: "running",
  next_action: "把整理结果写进周报.md",
  current_step_id: 3,
  steps: [
    { id: 1, status: "done" },
    { id: 2, status: "done" },
    { id: 3, status: "running" },
    { id: 4, status: "pending" },
  ],
  evidence_count: 7,
  error_count: 0,
};

const DONE_LEDGER: TaskLedgerView = { ...LEDGER, status: "completed", current_step_id: null };

/** 一次真实的"整理周报"运行：列目录 → 读文件 → 搜内容 → 翻资料 → 写文件 */
const BASE: StreamEvent[] = [
  { type: "session", session_id: "s1" },
  { type: "plan", steps: ["看看这几天写了什么", "挑出要汇报的", "整理成周报"] },
  { type: "action", action: "tool", reason: "先看看最近改过哪些文件，再决定读哪几篇" },
  { type: "tool_start", name: "list_files", args: {}, action_id: "a1" },
  { type: "tool_result", name: "list_files", action_id: "a1", ok: true, duration_seconds: 0.2, preview: "共 14 个文件，最近 3 天改过 5 个" },
  { type: "tool_start", name: "read_file", args: { path: "notes/2026-10-05 站会.md" }, action_id: "a2" },
  { type: "tool_result", name: "read_file", action_id: "a2", ok: true, duration_seconds: 1.1, preview: "读完 62 行，提到了接口排期和两个阻塞项" },
  { type: "tool_start", name: "search_files", args: { keyword: "阻塞" }, action_id: "a3" },
  { type: "tool_result", name: "search_files", action_id: "a3", ok: true, duration_seconds: 0.6, preview: "命中 3 个文件 5 行" },
  { type: "rag", hits: [{ path: "notes/周报模板.md", line: 12 }, { path: "notes/2026-10-02 复盘.md", line: 40 }] },
];

/** 正在写第四步（还没到 done） */
const EVENTS_RUNNING: StreamEvent[] = [
  ...BASE,
  { type: "tool_start", name: "write_note", args: { title: "周报 2026-10-07" }, action_id: "a4" },
];

/** 跑完了，这是挂到消息上的那份 */
const EVENTS_DONE: StreamEvent[] = [
  ...EVENTS_RUNNING,
  { type: "tool_result", name: "write_note", action_id: "a4", ok: true, duration_seconds: 0.9, preview: "已写入 notes/周报 2026-10-07.md" },
  { type: "delta", text: "" },
  { type: "done", stopped_by: "done", rounds: 4, seconds: 3.0, tokens: 8123 },
];

const DRAFT = "这周主要做了三件事：\n\n- **接口排期**定了，10-12 联调\n- 阻塞项还剩一个，等设计稿\n\n下周打算把**回归测试**补上。";

const SCENES: Record<string, { messages: ChatMessage[]; run: RunState; ledger: TaskLedgerView | null; waiting?: boolean }> = {
  empty: { messages: [], run: EMPTY_RUN, ledger: null },
  running: {
    messages: [{ role: "user", content: "把这几天的笔记整理成一份周报" }],
    run: play(EVENTS_RUNNING),
    ledger: LEDGER,
  },
  writing: {
    messages: [{ role: "user", content: "把这几天的笔记整理成一份周报" }],
    run: { ...play(EVENTS_DONE), phase: "writing", draft: DRAFT },
    ledger: LEDGER,
  },
  done: {
    messages: [
      { role: "user", content: "把这几天的笔记整理成一份周报" },
      {
        role: "assistant",
        content: "整理好了，写在《周报 2026-10-07》。\n\n- **接口排期**定了，10-12 联调\n- 阻塞项还剩一个，等设计稿\n\n原文在 `notes/2026-10-05 站会.md` 第 12 行。",
        run: play(EVENTS_DONE),
        ledger: DONE_LEDGER,
      },
    ],
    run: EMPTY_RUN,
    ledger: null,
  },
  waiting: {
    messages: [
      { role: "user", content: "把这几天的笔记整理成一份周报" },
      {
        role: "assistant",
        content: "要覆盖上周那份《周报 2026-09-30》，还是在后面另起一份？",
        run: { ...play(EVENTS_DONE), phase: "waiting", note: "要覆盖上周那份，还是另起一份？" },
        ledger: DONE_LEDGER,
      },
    ],
    run: EMPTY_RUN,
    ledger: null,
    waiting: true,
  },
  failed: {
    messages: [
      { role: "user", content: "把这几天的笔记整理成一份周报" },
      {
        role: "assistant",
        content: "笔记目录还没设置。",
        run: {
          ...play([
            { type: "plan", steps: ["看看目录里有什么"] },
            { type: "tool_start", name: "list_files", args: {}, action_id: "b1" },
            { type: "tool_result", name: "list_files", action_id: "b1", ok: false, duration_seconds: 0.3, preview: "工作根未设置" },
          ]),
          phase: "failed",
          endedAt: NOW,
          stoppedBy: "error",
          note: "工作根未设置",
        },
        ledger: null,
      },
    ],
    run: EMPTY_RUN,
    ledger: null,
  },
};

const FAKE_EXPERTS = [
  { id: "notes-butler", name: "笔记管家", hint: "整理、查找、记录笔记", skills: [], connectors: [], model: "" },
  { id: "researcher", name: "资料研究员", hint: "在本地资料里翻证据", skills: [], connectors: [], model: "" },
];
const FAKE_SKILLS = [
  { id: "general", name: "通用助手", hint: "什么都能问", version: "1" },
  { id: "weekly", name: "帮你写周报", hint: "按你笔记里这周的内容汇总", version: "1" },
  { id: "organize", name: "帮你整理文件", hint: "把乱掉的笔记归位", version: "1" },
];

function Desktop({ s, expand }: { s: string; expand: boolean }) {
  const sc = SCENES[s];
  return (
    <div className="app" style={{ height: 860, background: "var(--bg)" }}>
      <div className="main">
        <Chat
          messages={sc.messages}
          thinking={sc.run.phase !== "idle" && sc.run.phase !== "done"}
          disabled={false}
          onSend={() => {}}
          run={sc.run}
          ledger={sc.ledger}
          onCancel={() => {}}
          cancelling={false}
          waiting={!!sc.waiting}
          skills={FAKE_SKILLS as any}
          skillId="general"
          onSkillChange={() => {}}
          experts={FAKE_EXPERTS as any}
          expertId={null}
          onExpertChange={() => {}}
        />
      </div>
      {expand && <ExpandAll />}
    </div>
  );
}

/**
 * 截图时把手机容器钉死在 390×844。
 *
 * 为什么需要：headless 里 --window-size=390 给出的截图像素是 390，
 * 页面 JS 读到的 window.innerWidth 却是 504，两者对不上 —— 照那样自审，
 * 测的是 504 宽的版式，真正的 390 手机反而没验到（气泡右半截被裁掉才发现）。
 */
const FIXED_VP = { width: 390, height: 844, overflow: "hidden" } as const;

/**
 * 移动端视图。
 *
 * 不直接挂 <MobileChat />：它是自包含的（自己拉 SSE、自己管 run 状态），
 * 预览页灌不进数据，截出来的永远是空态。这里照它真实的 DOM 结构静态拼一份，
 * 跑同一套 CSS —— 移动端这次要验的是 390px 下的版式（溢出、换行、输入区高度），
 * 不是那套数据获取逻辑。
 */
function Mobile({ s }: { s: string }) {
  const sc = SCENES[s] ?? SCENES.empty;
  const run = sc.run;
  const led = sc.ledger;
  const thinking = run.phase !== "idle" && run.phase !== "done";

  return (
    <div className="mchat" style={FIXED_VP}>
      <header className="mchat-head">
        <button className="mchat-head-btn" onClick={() => {}}>
          文件
        </button>
        <div className="mchat-title">Spark 助手</div>
        <div className="mchat-menu-wrap">
          <button className="mchat-head-btn" onClick={() => {}}>
            ···
          </button>
        </div>
      </header>

      <div className="mfiles-workroot">
        <span className="mfiles-workroot-label">
          <PinIcon /> 处理范围
        </span>
        <span className="mfiles-workroot-value">未设置（默认只动你的笔记）</span>
      </div>

      <div className="mchat-scroll">
        {sc.messages.map((m: any, i: number) => (
          <div key={i} className={"bubble-row" + (m.role === "user" ? " user" : "")}>
            <div className="bubble">
              {m.role === "assistant" && m.run && <RunLine run={m.run} ledger={m.ledger} />}
              <div className="bubble-text">{renderMarkdown(m.content)}</div>
            </div>
          </div>
        ))}

        {thinking && (
          <>
            <RunLine run={run} ledger={led} />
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
            <div className="twiddle" aria-live="polite">
              <span className="twiddle-text">
                {run.phase === "connecting" ? "正在连上助手…" : "想想怎么下手…"}
              </span>
            </div>
          </>
        )}
      </div>

      <div className="mchat-composer-wrap">
        {run.phase === "waiting" && (
          <div className="awaiting" role="status">
            <span className="awaiting-dot" aria-hidden />
            它有个问题要问你，在下面回答就行
          </div>
        )}
        <div className={"composer" + (thinking ? " is-busy" : "")}>
          <textarea rows={1} placeholder="说要做什么，我来帮你办" disabled={thinking} />
          <div className="composer-bar">
            <div className="composer-mode">
              <button type="button" className="mode-chip" disabled={thinking}>
                什么都能问<span className="mode-caret" aria-hidden>▾</span>
              </button>
            </div>
            <button type="button" className="send" disabled={thinking}>
              {thinking ? "停下" : "发送"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * ?debug=1：把关键元素的几何量打到 DOM 里，用 --dump-dom 读出来。
 * 截图看不出「到底是 max-width 没生效还是文字没换行」，量一下最快。
 */
function GeometryProbe() {
  if (typeof window === "undefined") return null;
  window.setTimeout(() => {
    const pick = (sel: string) => {
      const el = document.querySelector<HTMLElement>(sel);
      if (!el) return `${sel}=缺失`;
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return `${sel}|x=${Math.round(r.x)} w=${Math.round(r.width)} scrollW=${el.scrollWidth} clientW=${el.clientWidth} maxW=${cs.maxWidth} ws=${cs.whiteSpace} fs=${cs.fontSize}`;
    };
    const sels = [
      ".mchat-scroll", ".bubble-row.user", ".bubble-row.user .bubble",
      ".bubble-row.user .bubble p", ".bubble-row.user .bubble-text",
    ];
    const lines = [sels.map(pick).join("\n")];

    // 横向溢出的元凶：把右边界超出视口的元素全列出来
    const vw = window.innerWidth;
    const over: string[] = [];
    document.querySelectorAll<HTMLElement>("*").forEach((el) => {
      const r = el.getBoundingClientRect();
      if (r.width === 0) return;
      if (r.right > vw + 1 || el.scrollWidth > vw + 1) {
        over.push(
          `${el.tagName.toLowerCase()}.${(el.className || "").toString().split(" ")[0]}` +
          `|right=${Math.round(r.right)} w=${Math.round(r.width)} scrollW=${el.scrollWidth}`,
        );
      }
    });
    lines.push(`viewport=${vw} 溢出元素 ${over.length} 个:\n` + over.join("\n"));
    const box = document.createElement("pre");
    box.id = "geo";
    box.textContent = lines.join("\n\n");
    document.body.appendChild(box);
  }, 200);
  return null;
}

/** 截图前把运行线和「用谁来办」菜单都点开 —— 测的就是真实的交互。 */
function ExpandAll() {
  if (typeof window !== "undefined") {
    window.setTimeout(() => {
      document.querySelectorAll<HTMLButtonElement>(".run-head:not(:disabled)").forEach((b) => {
        if (b.getAttribute("aria-expanded") === "false") b.click();
      });
      const mode = document.querySelector<HTMLButtonElement>(".mode-chip:not(:disabled)");
      if (mode && mode.getAttribute("aria-expanded") === "false") mode.click();
    }, 120);
  }
  return null;
}

function App() {
  const params = new URLSearchParams(window.location.search);
  const which = (params.get("s") ?? "empty").split(",");
  const expand = params.get("expand") === "1";
  const mobile = params.get("mobile") === "1";

  if (mobile) {
    const bare = params.get("bare") === "1";
    if (bare) {
      // 无边框全屏：.mchat 用的是 100vh，只有让它正好等于视口才不会被裁掉
      return (
        <StrictMode>
          <Mobile s={which[0]} />
          {params.get("debug") === "1" && <GeometryProbe />}
        </StrictMode>
      );
    }
    return (
      <StrictMode>
        <div style={{ display: "flex", gap: 24, padding: 24, alignItems: "flex-start" }}>
          {which.map((s) => (
            <div key={s} style={{ border: "2px solid #555" }}>
              <Mobile s={s} />
            </div>
          ))}
        </div>
      </StrictMode>
    );
  }

  return (
    <StrictMode>
      <div style={{ display: "flex", flexDirection: "column", gap: 24, padding: 24, alignItems: "center" }}>
        {which.map((s) => (
          <div key={s} style={{ width: 1180, border: "2px solid #555" }}>
            <div style={{ font: "12px monospace", color: "#fff", background: "#555", padding: "2px 8px" }}>
              {s}
            </div>
            <Desktop s={s} expand={expand} />
          </div>
        ))}
      </div>
    </StrictMode>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
