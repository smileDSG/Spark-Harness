import type { StreamEvent, TaskLedgerView } from "../types";

/**
 * 任务步骤条（M03 Task Ledger 的前端视图）—— 桌面端与移动端共用。
 *
 * 事件语义与合并规则只写这一份：桌面 Workspace 与移动 MobileChat 都通过
 * mergeTaskLedgerEvent 消费 SSE 事件，避免两端各自演化出不同的状态合并。
 * 后端事件契约：SSE `task_ledger`（legacy 投影）与 `task_ledger_changed`（标准事件）。
 */

export const LEDGER_STATUS_LABELS: Record<string, string> = {
  pending: "待开始",
  running: "进行中",
  paused: "已暂停",
  completed: "已完成",
  failed: "失败",
  blocked: "已阻塞",
  done: "已完成",
};

export const STEP_STATUS_LABELS: Record<string, string> = {
  pending: "待执行",
  running: "执行中",
  done: "已完成",
  failed: "失败",
  blocked: "已阻塞",
};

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

export function TaskLedgerPanel({ ledger }: { ledger: TaskLedgerView }) {
  const steps = Array.isArray(ledger.steps) ? ledger.steps : [];
  const status = ledger.status ?? "running";
  return (
    <section className="ledger-panel" aria-live="polite" aria-label="任务步骤状态">
      <div className="ledger-panel-head">
        <div className="ledger-title">
          <strong>任务步骤</strong>
          <span className={"ledger-status ledger-status-" + status}>
            {LEDGER_STATUS_LABELS[status] ?? status}
          </span>
        </div>
        <span className="ledger-next">
          下一步：{ledger.next_action ?? "继续处理"}
        </span>
      </div>
      {steps.length > 0 && (
        <ol className="ledger-steps">
          {steps.map((step) => (
            <li
              className={"ledger-step ledger-step-" + step.status}
              key={step.id}
              aria-current={ledger.current_step_id === step.id ? "step" : undefined}
            >
              <span className="ledger-step-index">{step.id}</span>
              <span className="ledger-step-status">
                {STEP_STATUS_LABELS[step.status] ?? step.status}
              </span>
            </li>
          ))}
        </ol>
      )}
      <div className="ledger-meta">
        <span>证据 {ledger.evidence_count ?? 0}</span>
        <span>错误 {ledger.error_count ?? 0}</span>
      </div>
    </section>
  );
}
