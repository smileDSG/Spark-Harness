// 一条对话消息。assistant 消息可以附带这次 Agent 运行的元信息（轮数/耗时/工具调用）。
export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  /** 这一轮助手是怎么干出来的。纯问答（没动手）时不带，界面上也就不会多出一条线。 */
  run?: RunState;
  /** 这一轮对应的后端任务账本快照。 */
  ledger?: TaskLedgerView | null;
  error?: boolean;
}

// /agent/stream 的 SSE 事件帧。字段随 type 变化，这里放宽为索引签名，按需取用。
export interface StreamEvent {
  type:
    | "session"
    | "status"
    | "action"
    | "plan"
    | "replan"
    | "tool_start"
    | "tool_result"
    | "reflect"
    | "delta"
    | "ask"
    | "task_ledger"
    | "task_ledger_changed"
    // Wave 5 子项1：Skill / RAG / Citation 结构化事件（旧 SSE 兼容出口）
    | "skill"
    | "rag"
    | "citation"
    // Wave 5 子项5：断线续传（run_id + seq）
    | "phase"
    | "done"
    | "error";
  [key: string]: any;
}

/** 检索命中（Wave 5 子项4：展示来源与行号，不展示内部 Prompt）。 */
export interface RagHit {
  path?: string;
  line?: number;
  end_line?: number;
  heading?: string;
  score?: number;
}

/** 运行过程观测面板要展示的结构化信息。 */
export interface RunTrace {
  skills: { id: string; version: string }[];
  citations: { path: string; line?: number; end_line?: number; heading?: string }[];
  tools: { name: string; status: "running" | "ok" | "failed"; preview?: string }[];
  approvals: { question: string }[];
  pending: string[];
}

/**
 * 运行线（Run Line）：把一次 agent 运行的过程压成一条可展开的时间线。
 *
 * 设计意图：过程默认只占一行，结果才占正文。用户要的是「它做了 5 件事」，
 * 不是「8123 tokens」。展开后每一步带自己的耗时与结果预览。
 */
export type RunPhase =
  | "idle"        // 没有在跑
  | "connecting"  // 请求已发出，还没收到过程事件
  | "thinking"    // 在想下一步
  | "acting"      // 有工具正在执行
  | "writing"     // 正文正在往外流
  | "waiting"     // 停下来等用户回答（stopped_by=ask_user）
  | "stopped"     // 被用户主动停下（stopped_by=cancelled）——不算失败
  | "done"
  | "failed";

export interface RunStep {
  key: string;
  kind: "plan" | "tool" | "thought";
  /** 动词短语，主动语态，例如「读 计划.md」。 */
  label: string;
  /** 展开后可见的补充说明：工具参数摘要或结果预览。 */
  detail?: string;
  status: "running" | "ok" | "failed";
  /** 该步耗时（毫秒）；未结束时为 undefined。 */
  ms?: number;
  /** 工具原名（kind=tool 时），用于把 tool_result 配回对应步骤。 */
  tool?: string;
  /** 后端 action_id，并行工具下比工具名更可靠的配对依据。 */
  callId?: string;
}

export interface RunState {
  phase: RunPhase;
  steps: RunStep[];
  /** 本次运行的开始时刻（毫秒时间戳），用于实时计时。 */
  startedAt: number | null;
  endedAt: number | null;
  /** done 帧回填的权威数据。 */
  rounds?: number;
  seconds?: number;
  tokens?: number;
  /** failed / waiting 时给人看的一句话。 */
  note?: string;
  /** 正在流式生成的正文草稿（delta 累积）。done 后搬进正式消息，这里清空。 */
  draft?: string;
  /** done 帧的 stopped_by 原值，用于判断该不该给一句「为什么停」。 */
  stoppedBy?: string;
  /** 这一轮翻到的本地资料（文件名 + 行号）。有出处才敢信 —— 默认折在过程里，不占正文。 */
  citations?: { path: string; line?: number }[];
  /** 运行记录 id（调试/回放用，来自帧上的 trace_id）。轮数/耗时/token 也在这一层，不再另开一处。 */
  traceId?: string;
}

export interface TaskLedgerStepView {
  id: number;
  status: string;
}

export interface TaskLedgerView {
  task_id?: string;
  ledger_event_id?: number;
  ledger_event_type?: string;
  status?: string;
  next_action?: string;
  current_step_id?: number | null;
  steps: TaskLedgerStepView[];
  evidence_count?: number;
  error_count?: number;
}

/** 自动化流程（Phase 103：定时任务 = 一条 prompt + 一个调度）。 */
export interface AutomationItem {
  id: number;
  owner: string;
  name: string;
  prompt: string;
  schedule: string;
  enabled: number;
  created_at: string;
  last_run_at: string | null;
  next_run_at: string | null;
  run_count: number;
}

export interface AutomationRun {
  id: number;
  automation_id: number;
  started_at: string;
  finished_at: string | null;
  status: string;
  answer_preview: string | null;
  trace_id: string | null;
  error: string | null;
}
