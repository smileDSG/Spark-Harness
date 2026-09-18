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
    | "done"
    | "error";
  [key: string]: any;
}
