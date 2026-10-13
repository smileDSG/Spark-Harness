import type { StreamEvent, TaskLedgerView } from "../types";

/**
 * 任务账本的合并规则 —— 桌面端与移动端共用这一份。
 *
 * 后端事件契约：SSE `task_ledger`（legacy 投影）与 `task_ledger_changed`（标准事件）。
 * 账本本身不再单独占一块面板：它现在是运行线（RunLine）展开后的骨架，
 * 因为「后端规划了几步」和「agent 实际做了几件事」是同一件事的两种说法，
 * 分成两块只会让人在两个地方找同一个答案。
 */
export function mergeTaskLedgerEvent(
  previous: TaskLedgerView | null,
  event: StreamEvent,
): TaskLedgerView {
  const payload = event.type === "task_ledger_changed"
    ? { ...event, ...(event.payload ?? {}) }
    : event;
  return {
    ...previous,
    task_id: payload.task_id ?? previous?.task_id,
    ledger_event_id: Number(payload.ledger_event_id ?? previous?.ledger_event_id ?? 0),
    ledger_event_type: payload.ledger_event_type ?? previous?.ledger_event_type,
    status: payload.status ?? previous?.status,
    next_action: payload.next_action ?? previous?.next_action,
    current_step_id:
      payload.current_step_id === undefined
        ? previous?.current_step_id
        : payload.current_step_id,
    steps: Array.isArray(payload.steps)
      ? payload.steps.map((step: { id: number; status: string }) => ({
        id: Number(step.id),
        status: String(step.status),
      }))
      : previous?.steps ?? [],
    evidence_count: Number(payload.evidence_count ?? previous?.evidence_count ?? 0),
    error_count: Number(payload.error_count ?? previous?.error_count ?? 0),
  };
}
