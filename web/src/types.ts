// 一条对话消息。assistant 消息可以附带这次 Agent 运行的元信息（轮数/耗时/工具调用）。
export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  meta?: {
    rounds: number;
    seconds: number;
    tokens: number;
    stopped_by: string;
    traceId: string;
    toolCalls: { tool?: string; args?: Record<string, unknown>; result?: string }[];
  };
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
