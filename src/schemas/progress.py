"""Serializable progress signals for loop-stability decisions.

The module deliberately compares compact, semantic summaries instead of raw
tool output.  A changed action fingerprint is only a hint; progress requires
new evidence or a meaningful task-state delta.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Literal

from pydantic import Field

from ._base import ContractModel


ProgressClassification = Literal[
    "progress",
    "repeat_with_progress",
    "retryable_failure",
    "no_progress",
    "oscillation",
    "checkpoint_replay",
]
LoopDecision = Literal[
    "continue",
    "retry",
    "alternative",
    "replan",
    "pause",
    "finish",
]


class ProgressSignal(ContractModel):
    """The compact evidence used to explain one loop decision."""

    contract_version: str = "1.0"
    action_fingerprint: str
    observation_digest: str
    state_delta: dict[str, Any] = Field(default_factory=dict)
    classification: ProgressClassification
    streak: int = Field(default=1, ge=1)
    reason: str = ""
    decision: LoopDecision = "continue"


def _compact_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def canonicalize_args(value: Any) -> Any:
    """Normalize JSON-like arguments so key order and whitespace do not fake progress."""
    if isinstance(value, dict):
        return {str(key): canonicalize_args(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, (list, tuple)):
        return [canonicalize_args(item) for item in value]
    if isinstance(value, set):
        return sorted(canonicalize_args(item) for item in value)
    if isinstance(value, str):
        return _compact_text(value)
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        return str(value)
    return value


def _digest(payload: Any) -> str:
    encoded = json.dumps(
        canonicalize_args(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


def action_fingerprint(action: Any, *, step_id: int | None = None, plan_version: int | None = None) -> str:
    """Return a stable action identity without including transient action IDs."""
    name = getattr(action, "name", None)
    args = getattr(action, "args", None)
    risk = getattr(action, "risk", None)
    if isinstance(action, dict):
        name = action.get("name")
        args = action.get("args", {})
        risk = action.get("risk")
        if step_id is None:
            step_id = action.get("step_id")
    if step_id is None:
        step_id = getattr(action, "step_id", None)
    payload = {
        "tool": str(name or ""),
        "args": canonicalize_args(args or {}),
        "risk": risk or "low",
        "step_id": step_id,
        "plan_version": plan_version,
    }
    return _digest(payload)


def observation_digest(observation: Any) -> str:
    """Digest only structured observation fields, never the full result body."""
    if isinstance(observation, dict):
        get = observation.get
    else:
        get = lambda key, default=None: getattr(observation, key, default)
    error = get("error")
    if hasattr(error, "to_dict"):
        error = error.to_dict()
    elif isinstance(error, dict):
        error = {
            key: error.get(key)
            for key in ("category", "code", "retryable", "outcome", "retry_after_ms")
        }
    payload = {
        "ok": bool(get("ok", False)),
        "error_kind": get("error_kind"),
        "retryable": bool(get("retryable", False)),
        "summary": _compact_text(get("summary", ""))[:240],
        "facts": sorted(_compact_text(item)[:160] for item in (get("facts", []) or [])),
        "evidence": sorted(_compact_text(item)[:160] for item in (get("evidence", []) or [])),
        "files_changed": sorted(_compact_text(item)[:160] for item in (get("files_changed", []) or [])),
        "file_effect": {
            str(key): _compact_text(value)[:160]
            for key, value in sorted((get("file_effect", {}) or {}).items(), key=lambda item: str(item[0]))
        },
        "effect_status": get("effect_status"),
        "error": error,
    }
    return _digest(payload)


def _action_tool(action: Any) -> str:
    if isinstance(action, dict):
        return str(action.get("name") or action.get("tool") or "")
    return str(getattr(action, "name", "") or "")


def progress_state_snapshot(state: Any) -> dict[str, Any]:
    """Extract a bounded semantic snapshot from AgentState, RunState, or a dict."""
    if state is None:
        return {}
    if isinstance(state, dict):
        raw = state
    elif hasattr(state, "to_dict"):
        raw = state.to_dict()
    else:
        raw = {
            "steps": getattr(state, "plan", getattr(state, "steps", [])),
            "current_step_id": getattr(state, "current_step_id", None),
            "action_ids_completed": getattr(state, "action_ids_completed", []),
            "pending_action": getattr(state, "pending_action", None),
            "last_observation": getattr(state, "last_observation", None),
        }
    steps = raw.get("steps", raw.get("plan", [])) or []
    normalized_steps = []
    done_steps = []
    evidence = set()
    unresolved = set()
    for item in steps:
        if hasattr(item, "to_dict"):
            item = item.to_dict()
        elif not isinstance(item, dict):
            item = {
                "id": getattr(item, "id", None),
                "status": getattr(item, "status", "pending"),
                "evidence": getattr(item, "evidence", []),
                "unresolved": getattr(item, "unresolved", []),
            }
        item_id = item.get("id")
        status = item.get("status", "pending")
        normalized_steps.append({"id": item_id, "status": status})
        if status == "done" and item_id is not None:
            done_steps.append(item_id)
        evidence.update(_compact_text(value)[:160] for value in (item.get("evidence", []) or []))
        unresolved.update(_compact_text(value)[:160] for value in (item.get("unresolved", []) or []))
    last_observation = raw.get("last_observation")
    if hasattr(last_observation, "to_dict"):
        last_observation = last_observation.to_dict()
    effect_status = (last_observation or {}).get("effect_status") if isinstance(last_observation, dict) else None
    pending = raw.get("pending_action")
    if hasattr(pending, "to_dict"):
        pending = pending.to_dict()
    return {
        "steps": normalized_steps,
        "done_steps": sorted(done_steps),
        "evidence": sorted(evidence),
        "unresolved": sorted(unresolved),
        "current_step_id": raw.get("current_step_id"),
        "action_ids_completed": sorted(str(item) for item in (raw.get("action_ids_completed", []) or [])),
        "pending_action_id": (pending or {}).get("id") if isinstance(pending, dict) else None,
        "effect_status": effect_status,
    }


def diff_progress(before: Any, after: Any) -> dict[str, Any]:
    """Return only semantic changes that can justify continuing the task."""
    left = progress_state_snapshot(before)
    right = progress_state_snapshot(after)
    delta: dict[str, Any] = {}
    semantic_changed = False
    for key in ("done_steps", "evidence", "action_ids_completed"):
        added = sorted(set(right.get(key, [])) - set(left.get(key, [])))
        removed = sorted(set(left.get(key, [])) - set(right.get(key, [])))
        if added:
            delta[f"{key}_added"] = added[:20]
            if key != "action_ids_completed":
                semantic_changed = True
        if removed:
            delta[f"{key}_removed"] = removed[:20]
            if key != "action_ids_completed":
                semantic_changed = True
    if left.get("unresolved") != right.get("unresolved"):
        delta["unresolved_before"] = left.get("unresolved", [])[:20]
        delta["unresolved_after"] = right.get("unresolved", [])[:20]
        semantic_changed = True
    for key in ("current_step_id", "pending_action_id", "effect_status"):
        if left.get(key) != right.get(key):
            delta[f"{key}_changed"] = {"from": left.get(key), "to": right.get(key)}
            # A first successful observation initializes the status field; it
            # is bookkeeping, not evidence that the task moved forward.
            if not (key == "effect_status" and left.get(key) is None and right.get(key) == "succeeded"):
                semantic_changed = True
    if left.get("steps") != right.get("steps"):
        delta["steps_changed"] = True
        semantic_changed = True
    # action_ids_completed is retained for replay/observability, but adding an
    # ID alone is bookkeeping and must not masquerade as task progress.
    delta["changed"] = semantic_changed
    return delta


def loop_decision(
    classification: ProgressClassification,
    *,
    streak: int = 1,
    retry_budget_remaining: int = 0,
    has_alternative: bool = True,
    max_no_progress: int = 2,
) -> LoopDecision:
    """Map a signal to a bounded scheduling hint; it never executes a tool."""
    if classification in ("progress", "repeat_with_progress", "checkpoint_replay"):
        return "continue"
    if classification == "retryable_failure":
        if retry_budget_remaining > 0:
            return "retry"
        return "alternative" if has_alternative else "pause"
    if classification == "oscillation":
        return "replan" if has_alternative else "pause"
    if streak >= max_no_progress:
        return "replan" if has_alternative else "pause"
    return "alternative" if has_alternative else "pause"


class ProgressTracker:
    """Small in-memory tracker used by one _drive invocation."""

    def __init__(self):
        self.history: list[dict[str, Any]] = []

    def evaluate(
        self,
        action: Any,
        observation: Any,
        *,
        before_state: Any = None,
        after_state: Any = None,
        replayed: bool = False,
        retry_budget_remaining: int = 0,
        has_alternative: bool = True,
    ) -> ProgressSignal:
        fingerprint = action_fingerprint(action)
        digest = observation_digest(observation)
        delta = diff_progress(before_state, after_state)
        previous = self.history[-1] if self.history else None
        same_action = bool(previous and previous["action_fingerprint"] == fingerprint)
        same_observation = bool(previous and previous["observation_digest"] == digest)
        same_tool = bool(previous and previous["tool"] == _action_tool(action))
        if replayed:
            classification = "checkpoint_replay"
            reason = "checkpoint replay reused a completed action"
        elif getattr(observation, "retryable", False):
            classification = "retryable_failure"
            reason = "tool reported a bounded retryable failure"
        elif not getattr(observation, "ok", False):
            classification = "no_progress"
            reason = "non-retryable failure produced no task progress"
        elif not previous:
            classification = "progress"
            reason = "first structured observation for this loop"
        elif previous and not same_observation and (same_action or same_tool or delta.get("changed") or getattr(observation, "ok", False)):
            classification = "repeat_with_progress"
            reason = "successful action produced a new observation or state change"
        elif (
            len(self.history) >= 2
            and fingerprint == self.history[-2]["action_fingerprint"]
            and fingerprint != self.history[-1]["action_fingerprint"]
            and not delta.get("changed")
        ):
            classification = "oscillation"
            reason = "action path returned to an earlier point without state change"
        else:
            classification = "no_progress"
            reason = "observation and semantic task state did not change"
        streak = 1
        if previous and previous["classification"] == classification:
            streak = previous["streak"] + 1
        signal = ProgressSignal(
            action_fingerprint=fingerprint,
            observation_digest=digest,
            state_delta=delta,
            classification=classification,
            streak=streak,
            reason=reason,
            decision=loop_decision(
                classification,
                streak=streak,
                retry_budget_remaining=retry_budget_remaining,
                has_alternative=has_alternative,
            ),
        )
        self.history.append({
            "action_fingerprint": fingerprint,
            "observation_digest": digest,
            "tool": _action_tool(action),
            "classification": classification,
            "streak": streak,
        })
        return signal

