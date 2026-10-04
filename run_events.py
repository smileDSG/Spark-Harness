"""Agent 运行事件的统一创建与收集入口。"""

from __future__ import annotations

from contracts import RunEvent, TaskLedgerEvent


_WORKER_EVENT_PROJECTION = {
    "queued": ("run_started", {"phase": "queued"}),
    "lease_expired": ("phase_changed", {"from_phase": "running", "to_phase": "recovering"}),
    "reclaimed": ("phase_changed", {"from_phase": "recovering", "to_phase": "running"}),
    "cancelled": ("run_finished", {"stopped_by": "cancelled"}),
    "completed": ("run_finished", {"stopped_by": "done"}),
    "failed": ("run_failed", {}),
    "retry_scheduled": ("phase_changed", {"from_phase": "running", "to_phase": "queued"}),
}


def project_worker_job_event(event: dict) -> RunEvent:
    """把 durable job 审计事件投影为可复用的标准 RunEvent。"""
    event_type = event.get("event_type")
    projected_type, phase_payload = _WORKER_EVENT_PROJECTION.get(
        event_type, ("phase_changed", {"to_phase": "unknown"}),
    )
    job_id = str(event.get("job_id") or "")
    run_id = str(event.get("run_id") or f"job:{job_id}")
    raw_payload = event.get("payload") or {}
    try:
        attempt = int(event.get("attempt", raw_payload.get("attempt", 0)) or 0)
    except (TypeError, ValueError):
        attempt = 0
    worker_id = str(event.get("worker_id") or raw_payload.get("worker_id") or "")
    payload = {
        **phase_payload,
        **raw_payload,
        "job_id": job_id,
        "source_event_id": int(event["event_id"]),
        "job_event_type": event_type,
        "attempt": max(0, attempt),
        "worker_id": worker_id,
        "created_at": event.get("created_at"),
    }
    return RunEvent(
        type=projected_type,
        sequence=int(event["event_id"]),
        trace_id=f"job:{job_id}",
        run_id=run_id,
        payload=payload,
    )


def project_worker_job_events(events: list[dict]) -> list[RunEvent]:
    """按 durable cursor 顺序投影一批 worker job 事件。"""
    return [project_worker_job_event(event) for event in events]


class EventSink:
    """为一次运行生成顺序稳定的 RunEvent。"""

    def __init__(self, run_id: str, trace_id: str, emit=None):
        self.run_id = run_id
        self.trace_id = trace_id
        self._legacy_emit = emit
        self._events: list[RunEvent] = []

    def emit(self, event_type: str, **payload) -> RunEvent:
        action_id = payload.pop("action_id", None)
        step_id = payload.pop("step_id", None)
        tokens = payload.pop("tokens", 0)
        duration_seconds = payload.pop("duration_seconds", 0.0)
        return self._emit_event(
            event_type, payload=payload, action_id=action_id, step_id=step_id,
            tokens=tokens, duration_seconds=duration_seconds,
        )

    def events(self) -> list[RunEvent]:
        return list(self._events)

    def accept_task_ledger_event(self, event: TaskLedgerEvent | dict) -> RunEvent:
        """把账本的紧凑投影转成标准事件，并保留旧 SSE 事件出口。"""
        if not isinstance(event, TaskLedgerEvent):
            event = TaskLedgerEvent.model_validate(event)
        payload = {
            "task_id": event.task_id,
            "ledger_event_id": event.event_id,
            "ledger_event_type": event.event_type,
            "state_version": event.state_version,
            "ledger_version": event.ledger_version,
            **event.payload,
        }
        return self.emit(
            "task_ledger_changed",
            step_id=event.payload.get("current_step_id"),
            **payload,
        )

    def accept_legacy(self, legacy_event: dict) -> RunEvent | None:
        """接收旧 emit 字典，转换成标准事件后再兼容输出。"""
        kind = legacy_event.get("type")
        if kind == "model_call":
            payload = {key: value for key, value in legacy_event.items() if key != "type"}
            action_id = payload.pop("action_id", None)
            step_id = payload.pop("step_id", None)
            tokens = payload.pop("tokens", 0)
            duration_seconds = payload.pop("duration_seconds", 0.0)
            return self._emit_event(
                "model_call", payload=payload, action_id=action_id,
                step_id=step_id, tokens=tokens,
                duration_seconds=duration_seconds,
            )
        event_types = {
            "status": "mode_decided",
            "action": "action_requested",
            "plan": "plan_created",
            "tool_start": "action_requested",
            "tool_result": "observation_received",
            "progress_evaluated": "progress_evaluated",
            "loop_decision": "loop_decision",
            "reflect": "reflection_verdict",
            "replan": "plan_changed",
            "delta": "output_delta",
            "ask": "user_input_requested",
        }
        event_type = event_types.get(kind)
        if event_type is None:
            return None

        payload = {key: value for key, value in legacy_event.items() if key != "type"}
        payload["legacy_type"] = kind
        action_id = payload.pop("action_id", None)
        step_id = payload.pop("step_id", None)
        tokens = payload.pop("tokens", 0)
        duration_seconds = payload.pop("duration_seconds", 0.0)
        return self._emit_event(
            event_type, payload=payload, action_id=action_id, step_id=step_id,
            tokens=tokens, duration_seconds=duration_seconds,
        )

    @staticmethod
    def _to_legacy(event: RunEvent) -> dict | None:
        payload = event.payload
        legacy_type = payload.get("legacy_type")
        if legacy_type:
            return {
                "type": legacy_type,
                **{key: value for key, value in payload.items() if key != "legacy_type"},
                **({"action_id": event.action_id} if event.action_id else {}),
                **({"step_id": event.step_id} if event.step_id is not None else {}),
            }
        if event.type == "mode_decided":
            return {
                "type": "status",
                "text": f"起步档位：{payload.get('mode')}（复杂度 {payload.get('complexity')}）",
            }
        if event.type == "phase_changed":
            return {
                "type": "phase",
                "from_phase": payload.get("from_phase"),
                "phase": payload.get("to_phase"),
                "state_version": payload.get("state_version"),
            }
        if event.type == "task_ledger_changed":
            return {
                "type": "task_ledger",
                **payload,
                **({"step_id": event.step_id} if event.step_id is not None else {}),
            }
        # Wave 5：Skill / RAG / Citation 结构化事件 —— 给旧 SSE 一个可识别的兼容出口。
        if event.type == "skill_invoked":
            return {
                "type": "skill",
                "id": payload.get("skill_id"),
                "version": payload.get("version"),
            }
        if event.type == "rag_retrieved":
            return {
                "type": "rag",
                "query": payload.get("query"),
                "hit_count": payload.get("hit_count"),
                "hits": payload.get("hits"),
            }
        if event.type == "citation_emitted":
            return {
                "type": "citation",
                "path": payload.get("path"),
                "line": payload.get("line"),
                "end_line": payload.get("end_line"),
                "heading": payload.get("heading"),
                "score": payload.get("score"),
            }
        return None

    def _emit_event(
        self, event_type: str, *, payload: dict, action_id: str | None = None,
        step_id: int | None = None, tokens: int = 0, duration_seconds: float = 0.0,
    ) -> RunEvent:
        event = RunEvent(
            type=event_type,
            sequence=len(self._events) + 1,
            trace_id=self.trace_id,
            run_id=self.run_id,
            step_id=step_id,
            action_id=action_id,
            payload=payload,
            tokens=tokens,
            duration_seconds=duration_seconds,
        )
        self._events.append(event)
        legacy_event = self._to_legacy(event)
        if legacy_event is not None and self._legacy_emit is not None:
            try:
                self._legacy_emit(legacy_event)
            except Exception as err:
                print(f"[event] 输出回调失败（不影响本次运行）：{type(err).__name__}: {err}")
        return event
