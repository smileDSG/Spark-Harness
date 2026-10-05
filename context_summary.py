"""稳定会话摘要的确定性回退实现。

本模块不调用模型，只把被移动窗口淘汰的旧消息压成带来源和版本的短摘要。
后续可替换为模型摘要器，但失败时仍能退回这条确定性路径。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from prompt_context import estimate_tokens


def _clean_history(history: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    clean = []
    for message in history or ():
        role = str(message.get("role") or "")
        content = str(message.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            item: dict[str, Any] = {"role": role, "content": content}
            raw_id = message.get("message_id", message.get("id"))
            try:
                if raw_id not in (None, ""):
                    item["message_id"] = int(raw_id)
            except (TypeError, ValueError):
                # 老调用方可能只传 role/content；没有稳定游标时退回旧策略。
                pass
            clean.append(item)
    return clean


def _fit_slice(text: str, budget: int, *, from_end: bool = False) -> str:
    if budget <= 0:
        return ""
    if estimate_tokens(text) <= budget:
        return text
    low, high = 1, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        candidate = text[-middle:] if from_end else text[:middle]
        if estimate_tokens(candidate) <= budget:
            low = middle
        else:
            high = middle - 1
    return text[-low:] if from_end else text[:low]


def _clip_tokens(text: str, budget: int) -> str:
    if estimate_tokens(text) <= budget:
        return text
    marker = "\n…\n"
    if estimate_tokens(marker) >= budget:
        return _fit_slice(text, budget)
    available = budget - estimate_tokens(marker)
    head_budget = max(1, available // 2)
    tail_budget = max(1, available - head_budget)
    head = _fit_slice(text, head_budget)
    tail = _fit_slice(text, tail_budget, from_end=True)
    result = head.rstrip() + marker + tail.lstrip()
    while estimate_tokens(result) > budget and len(head) > 1:
        head = head[:-1]
        result = head.rstrip() + marker + tail.lstrip()
    return result


@dataclass(frozen=True)
class RollingSummary:
    text: str
    version: int = 1
    source: str = "deterministic"
    covered_messages: int = 0
    covered_message_id: int = 0
    updated_at: str = ""
    fallback: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "version": self.version,
            "source": self.source,
            "covered_messages": self.covered_messages,
            "covered_message_id": self.covered_message_id,
            "updated_at": self.updated_at,
            "fallback": self.fallback,
        }


class RollingSummaryBuilder:
    """判断是否需要摘要，并生成可审计的稳定回退摘要。"""

    def __init__(
        self,
        *,
        recent_messages: int = 6,
        trigger_tokens: int = 800,
        max_summary_tokens: int = 320,
    ):
        if recent_messages < 1 or trigger_tokens < 1 or max_summary_tokens < 1:
            raise ValueError("摘要策略参数必须大于 0")
        self.recent_messages = recent_messages
        self.trigger_tokens = trigger_tokens
        self.max_summary_tokens = max_summary_tokens

    def should_summarize(self, history: Sequence[Mapping[str, Any]] | None) -> bool:
        clean = _clean_history(history)
        return (
            len(clean) > self.recent_messages
            or estimate_tokens(clean) > self.trigger_tokens
        )

    def build(
        self,
        history: Sequence[Mapping[str, Any]] | None,
        *,
        previous: RollingSummary | Mapping[str, Any] | None = None,
    ) -> RollingSummary | None:
        clean = _clean_history(history)
        if len(clean) <= self.recent_messages:
            return None
        older = clean[:-self.recent_messages]
        previous_data = (
            previous.to_dict() if isinstance(previous, RollingSummary)
            else dict(previous or {})
        )
        previous_text = str(previous_data.get("text") or "").strip()
        previous_cursor = int(previous_data.get("covered_message_id") or 0)
        previous_count = int(previous_data.get("covered_messages") or 0)
        has_ids = any("message_id" in message for message in older)

        # 有消息主键时只把上次摘要之后新淘汰的消息合并进去；没有主键的旧
        # 调用方继续使用原来的整段确定性摘要策略。
        if previous_text and previous_cursor and has_ids:
            incremental = [
                message for message in older
                if int(message.get("message_id") or 0) > previous_cursor
            ]
            if not incremental:
                return RollingSummary(
                    text=previous_text,
                    version=max(1, int(previous_data.get("version") or 1)),
                    source=str(previous_data.get("source") or "deterministic"),
                    covered_messages=previous_count,
                    covered_message_id=previous_cursor,
                    updated_at=str(previous_data.get("updated_at") or ""),
                    fallback=bool(previous_data.get("fallback")),
                )
            source_messages = incremental
            base_lines = [previous_text]
            covered_count = previous_count + len(incremental)
        else:
            source_messages = older
            base_lines = []
            covered_count = len(older)

        lines = list(base_lines)
        for message in source_messages:
            label = "用户目标" if message["role"] == "user" else "助手结论"
            lines.append(f"- {label}：{message['content']}")
        text = _clip_tokens("\n".join(lines), self.max_summary_tokens)
        if not text:
            return None
        version = int(previous_data.get("version") or 0) + 1
        covered_ids = [
            int(message["message_id"])
            for message in older
            if message.get("message_id") not in (None, "")
        ]
        return RollingSummary(
            text=text,
            version=max(1, version),
            source="deterministic",
            covered_messages=covered_count,
            covered_message_id=max(covered_ids, default=previous_cursor),
            updated_at=datetime.now(timezone.utc).isoformat(),
            fallback=False,
        )

    def pending_messages(
        self,
        history: Sequence[Mapping[str, Any]] | None,
        *,
        previous: RollingSummary | Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """返回本轮摘要需要覆盖的消息（与 build() 的口径完全一致）。

        有上次摘要游标时只返回游标之后新淘汰的消息（增量）；没有稳定游标
        或没有旧摘要时返回全部被淘汰的旧消息。不需要摘要（未超过
        recent_messages）时返回空列表。供模型摘要器选择 Prompt 输入，
        保证"模型看到的"和"确定性路径覆盖的"是同一批消息。
        """
        clean = _clean_history(history)
        if len(clean) <= self.recent_messages:
            return []
        older = clean[:-self.recent_messages]
        previous_data = (
            previous.to_dict() if isinstance(previous, RollingSummary)
            else dict(previous or {})
        )
        previous_text = str(previous_data.get("text") or "").strip()
        previous_cursor = int(previous_data.get("covered_message_id") or 0)
        has_ids = any("message_id" in message for message in older)
        if previous_text and previous_cursor and has_ids:
            return [
                message for message in older
                if int(message.get("message_id") or 0) > previous_cursor
            ]
        return older

    def fallback(
        self,
        history: Sequence[Mapping[str, Any]] | None,
        *,
        previous: RollingSummary | Mapping[str, Any] | None = None,
        reason: str = "summary_failed",
    ) -> RollingSummary | None:
        """摘要器异常时保留旧摘要；没有旧摘要则走确定性摘要。"""
        if previous:
            data = previous.to_dict() if isinstance(previous, RollingSummary) else dict(previous)
            text = str(data.get("text") or "").strip()
            if text:
                return RollingSummary(
                    text=text,
                    version=int(data.get("version") or 1),
                    source=str(data.get("source") or "previous"),
                    covered_messages=int(data.get("covered_messages") or 0),
                    covered_message_id=int(data.get("covered_message_id") or 0),
                    updated_at=str(data.get("updated_at") or ""),
                    fallback=True,
                )
        result = self.build(history)
        if result is None:
            return None
        return RollingSummary(
            text=result.text + f"\n- 回退原因：{reason}",
            version=result.version,
            source=result.source,
            covered_messages=result.covered_messages,
            covered_message_id=result.covered_message_id,
            updated_at=result.updated_at,
            fallback=True,
        )
