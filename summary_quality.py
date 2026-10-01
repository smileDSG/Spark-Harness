"""滚动摘要的确定性质量门与回滚选择。

摘要器可以替换为模型，但写入会话状态前必须先通过这层结构校验。
质量门不判断模型回答是否正确，只负责拦截空摘要、超预算、游标回退和
显式事实丢失，避免坏摘要覆盖一个仍可恢复的旧版本。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from prompt_context import estimate_tokens


def _data(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if hasattr(value, "to_dict"):
        return dict(value.to_dict())
    if hasattr(value, "model_dump"):
        return dict(value.model_dump())
    return dict(value)


def _integer(data: Mapping[str, Any], key: str) -> int:
    try:
        return int(data.get(key) or 0)
    except (TypeError, ValueError):
        return 0


@dataclass(frozen=True)
class SummaryQualityReport:
    accepted: bool
    decision: str
    reason_codes: tuple[str, ...]
    token_count: int
    max_tokens: int
    version: int
    previous_version: int
    covered_message_id: int
    previous_covered_message_id: int
    required_facts: tuple[str, ...]
    retained_facts: tuple[str, ...]
    missing_facts: tuple[str, ...]
    forbidden_facts: tuple[str, ...]

    @property
    def forbidden_present(self) -> tuple[str, ...]:
        return self.forbidden_facts

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "decision": self.decision,
            "reason_codes": list(self.reason_codes),
            "token_count": self.token_count,
            "max_tokens": self.max_tokens,
            "version": self.version,
            "previous_version": self.previous_version,
            "covered_message_id": self.covered_message_id,
            "previous_covered_message_id": self.previous_covered_message_id,
            "required_facts": list(self.required_facts),
            "retained_facts": list(self.retained_facts),
            "missing_facts": list(self.missing_facts),
            "forbidden_facts": list(self.forbidden_facts),
        }


def evaluate_summary(
    candidate: Any,
    *,
    previous: Any = None,
    max_tokens: int = 320,
    required_facts: Iterable[str] = (),
    forbidden_facts: Iterable[str] = (),
) -> SummaryQualityReport:
    """评估候选摘要；required/forbidden facts 由评测集或上层业务提供。"""
    candidate_data = _data(candidate)
    previous_data = _data(previous)
    text = str(candidate_data.get("text") or candidate_data.get("content") or "").strip()
    previous_text = str(previous_data.get("text") or previous_data.get("content") or "").strip()
    required = tuple(str(item) for item in required_facts if str(item))
    forbidden = tuple(str(item) for item in forbidden_facts if str(item))
    retained = tuple(item for item in required if item in text)
    present_forbidden = tuple(item for item in forbidden if item in text)
    token_count = estimate_tokens(text) if text else 0
    max_allowed = max(1, int(max_tokens))
    version = _integer(candidate_data, "version")
    previous_version = _integer(previous_data, "version")
    cursor = _integer(candidate_data, "covered_message_id")
    previous_cursor = _integer(previous_data, "covered_message_id")
    reasons: list[str] = []
    if not text:
        reasons.append("empty_summary")
    if token_count > max_allowed:
        reasons.append("over_budget")
    if previous_text and version < previous_version:
        reasons.append("version_regressed")
    if previous_text and cursor < previous_cursor:
        reasons.append("cursor_regressed")
    missing = tuple(item for item in required if item not in text)
    if missing:
        reasons.append("required_fact_missing")
    if present_forbidden:
        reasons.append("forbidden_fact_present")
    accepted = not reasons
    return SummaryQualityReport(
        accepted=accepted,
        decision="accept_candidate" if accepted else "rollback_previous",
        reason_codes=tuple(reasons),
        token_count=token_count,
        max_tokens=max_allowed,
        version=version,
        previous_version=previous_version,
        covered_message_id=cursor,
        previous_covered_message_id=previous_cursor,
        required_facts=required,
        retained_facts=retained,
        missing_facts=missing,
        forbidden_facts=present_forbidden,
    )


def choose_summary(candidate: Any, previous: Any, report: SummaryQualityReport) -> Any:
    """质量门通过才使用候选；失败时返回旧摘要，防止坏版本覆盖。"""
    if report.accepted and candidate is not None:
        return candidate
    return previous

