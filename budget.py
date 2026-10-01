"""M01 · Budget Ledger。

预算不是一个总数字，而是可观察、可预留、可提交的账本。类别至少区分：
system、history、summary、skill、memory、retrieval、tool_result、output。

账本只管理额度，不决定如何压缩具体内容；压缩策略通过 `compression_action()`
告诉上层当前压力级别，并记录事件，实际裁剪由 Prompt/RAG/Tool 层执行。
"""

from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from time import monotonic
from typing import Any


BUDGET_CATEGORIES = (
    "system",
    "history",
    "summary",
    "skill",
    "memory",
    "retrieval",
    "tool_result",
    "output",
)

NORMAL_THRESHOLD = 0.80
URGENT_THRESHOLD = 0.95


class BudgetError(Exception):
    """预算参数非法或 reservation 状态错误。"""


class BudgetExceeded(BudgetError):
    """预留会超过总预算。"""


# 兼容现有 Loop 的旧名称；新代码优先使用 BudgetExceeded。
BudgetLimitError = BudgetExceeded


@dataclass(frozen=True)
class Reservation:
    """一次预留的不可变句柄，提交/释放都必须用它。"""

    id: str
    kind: str
    amount: int


class BudgetLedger:
    """线程安全的单次运行预算账本。

    `limit` 是总额度（token 或秒），`used` 是已提交消耗，`reserved` 是尚未提交
    的预留。可用额度 = limit - used - reserved。`events` 只追加，方便 trace/replay。
    """

    def __init__(self, limit: int | None = None, *, unit: str = "tokens",
                 categories: tuple[str, ...] = BUDGET_CATEGORIES,
                 token_budget: int | None = None, seconds_budget: float | None = None,
                 clock=None, scope: str = "root"):
        # token_budget/seconds_budget 是既有 Agent Loop 的兼容接口；M01 新接口仍使用 limit。
        if limit is None and token_budget is None:
            try:
                import config
                token_budget = config.MAX_TOKENS_BUDGET
                if seconds_budget is None:
                    seconds_budget = config.MAX_SECONDS
            except (ImportError, AttributeError):
                token_budget = 0
        if limit is None:
            limit = token_budget if token_budget is not None else 0
        if limit < 0:
            raise ValueError("预算上限不能为负数")
        if not unit or not unit.strip():
            raise ValueError("预算单位不能为空")
        if not categories or len(set(categories)) != len(categories):
            raise ValueError("预算类别必须非空且不能重复")
        self.limit = int(limit)
        self.unit = unit.strip()
        self.categories = tuple(categories)
        self.token_budget = int(token_budget if token_budget is not None else self.limit)
        self.seconds_budget = seconds_budget
        self._clock = clock or monotonic
        self._started_at = self._clock()
        self._spent_by_stage: dict[str, int] = {}
        self._spent_by_bucket: dict[str, int] = {kind: 0 for kind in self.categories}
        self._used = {kind: 0 for kind in self.categories}
        self._reserved = {kind: 0 for kind in self.categories}
        self._reservations: dict[str, Reservation] = {}
        self._events: list[dict[str, Any]] = []
        self._context_estimates: list[dict[str, Any]] = []
        self._next_id = 0
        self._lock = RLock()
        self.scope = str(scope or "root")
        self._parent: BudgetLedger | None = None
        self._merged = False

    def fork(self, limit: int | None = None, *, scope: str = "child") -> "BudgetLedger":
        """创建局部账本；父账本在显式 ``merge_child`` 时汇总一次。"""
        if not scope or not scope.strip():
            raise BudgetError("子预算 scope 不能为空")
        available = max(0, self.remaining)
        child_limit = available if limit is None else int(limit)
        if child_limit < 0:
            raise BudgetError("子预算上限不能为负数")
        if child_limit > available:
            raise BudgetExceeded(
                f"子预算 {child_limit}{self.unit} 超过父账本剩余 {available}{self.unit}"
            )
        child = BudgetLedger(
            token_budget=child_limit,
            seconds_budget=self.seconds_budget,
            categories=self.categories,
            clock=self._clock,
            scope=scope.strip(),
        )
        child._parent = self
        return child

    def merge_child(self, child: "BudgetLedger") -> None:
        """把子账本的局部用量合并到父账本，重复合并会被拒绝。"""
        if not isinstance(child, BudgetLedger) or child._parent is not self:
            raise BudgetError("子账本不属于当前父账本")
        if child._merged:
            raise BudgetError(f"子账本已合并：{child.scope}")
        for kind, usage in child.by_category().items():
            amount = int(usage.get("used") or 0)
            if amount:
                self.spend(amount, bucket=kind, stage=f"child:{child.scope}")
        with self._lock:
            for estimate in child.snapshot().get("context_estimates", []):
                copied = dict(estimate)
                metadata = dict(copied.get("metadata") or {})
                metadata["scope"] = child.scope
                copied["metadata"] = metadata
                self._context_estimates.append(copied)
            self._events.append({
                "event": "child_budget_merged",
                "scope": child.scope,
                "by_category": child.by_category(),
            })
        child._merged = True

    def _validate_kind(self, kind: str) -> str:
        if kind not in self.categories:
            raise BudgetError(f"未知预算类别：{kind}")
        return kind

    @property
    def used(self) -> int:
        with self._lock:
            return sum(self._used.values())

    @property
    def reserved(self) -> int:
        with self._lock:
            return sum(self._reserved.values())

    @property
    def remaining(self) -> int:
        with self._lock:
            return self.limit - self.used - self.reserved

    @property
    def ratio(self) -> float:
        if self.limit == 0:
            return 1.0
        return (self.used + self.reserved) / self.limit

    def by_category(self) -> dict[str, dict[str, int]]:
        with self._lock:
            return {
                kind: {"used": self._used[kind], "reserved": self._reserved[kind]}
                for kind in self.categories
            }

    def reserve(self, kind: str | int, amount: int | str = 0) -> Reservation:
        """预留额度；兼容新式 reserve(kind, amount) 与旧式 reserve(amount, kind)。"""
        if isinstance(kind, int):
            old_amount = kind
            kind = amount if isinstance(amount, str) and amount else "output"
            amount = old_amount
        kind = self._validate_kind(str(kind))
        amount = int(amount)
        if amount < 0:
            raise BudgetError("预留额度不能为负数")
        with self._lock:
            if amount > self.remaining:
                self._events.append({"event": "reserve_rejected", "kind": kind, "amount": amount})
                raise BudgetExceeded(
                    f"预算不足：需要 {amount}{self.unit}，剩余 {self.remaining}{self.unit}"
                )
            self._next_id += 1
            reservation = Reservation(f"r{self._next_id}", kind, int(amount))
            self._reservations[reservation.id] = reservation
            self._reserved[kind] += amount
            self._events.append({"event": "reserve", "id": reservation.id, "kind": kind, "amount": amount})
            return reservation

    def commit(self, reservation: Reservation, actual: int | None = None, *, actual_tokens: int | None = None) -> None:
        """提交实际消耗并释放预留差额；实际值不能超过预留值。"""
        if actual is None:
            actual = actual_tokens
        if actual is None:
            raise BudgetError("必须提供实际消耗")
        if actual < 0:
            raise BudgetError("实际消耗不能为负数")
        with self._lock:
            current = self._reservations.pop(reservation.id, None)
            if current is None or current != reservation:
                raise BudgetError(f"无效或已处理的 reservation：{reservation.id}")
            if actual > current.amount:
                # 不能把已承诺的预算悄悄超支；调用方应重新 reserve。
                self._reservations[reservation.id] = current
                raise BudgetExceeded(
                    f"实际消耗 {actual}{self.unit} 超过预留 {current.amount}{self.unit}"
                )
            self._reserved[current.kind] -= current.amount
            self._used[current.kind] += actual
            self._events.append({
                "event": "commit", "id": current.id, "kind": current.kind,
                "reserved": current.amount, "actual": actual,
            })

    def release(self, reservation: Reservation) -> None:
        """取消预留，不计入已用额度。"""
        with self._lock:
            current = self._reservations.pop(reservation.id, None)
            if current is None or current != reservation:
                raise BudgetError(f"无效或已处理的 reservation：{reservation.id}")
            self._reserved[current.kind] -= current.amount
            self._events.append({"event": "release", "id": current.id, "kind": current.kind,
                                 "amount": current.amount})

    @property
    def tokens(self) -> int:
        return self.used

    @tokens.setter
    def tokens(self, value: int) -> None:
        if value < 0:
            raise BudgetError("token 消耗不能为负数")
        with self._lock:
            current = self.used
            delta = value - current
            if delta:
                self._used["output"] += delta
                self._spent_by_bucket["output"] += delta
                self._events.append({"event": "set_tokens", "amount": delta})

    @property
    def started(self) -> float:
        return self._started_at

    @started.setter
    def started(self, value: float) -> None:
        self._started_at = value

    @property
    def reserved_tokens(self) -> int:
        return self.reserved

    def spend(self, amount: int, bucket: str = "output", *, stage: str | None = None) -> None:
        """兼容 Agent Loop 的直接记账接口；已完成调用允许超额入账。"""
        if amount < 0:
            raise BudgetError("实际消耗不能为负数")
        bucket = bucket if bucket in self.categories else "output"
        with self._lock:
            self._used[bucket] += amount
            self._spent_by_bucket[bucket] += amount
            if stage:
                self._spent_by_stage[stage] = self._spent_by_stage.get(stage, 0) + amount
            self._events.append({"event": "spend", "kind": bucket, "amount": amount, "stage": stage})

    def remaining_ratio(self) -> float:
        """返回 token 与时间预算中更紧的一项的剩余比例。"""
        token_ratio = 0.0 if self.token_budget == 0 else max(
            0.0, (self.token_budget - self.tokens - self.reserved_tokens) / self.token_budget
        )
        if self.seconds_budget is None or self.seconds_budget <= 0:
            return token_ratio
        elapsed = self._clock() - self._started_at
        time_ratio = max(0.0, (self.seconds_budget - elapsed) / self.seconds_budget)
        return min(token_ratio, time_ratio)

    def reason(self) -> str | None:
        # 预留额度也属于本轮不可再分配的预算占用；达到上限时立即触发保护。
        if self.tokens + self.reserved_tokens >= self.token_budget:
            return "token_budget"
        if self.seconds_budget is not None and self._clock() - self._started_at >= self.seconds_budget:
            return "time_budget"
        return None

    def to_json(self) -> str:
        import json
        return json.dumps(self.snapshot(), ensure_ascii=False, sort_keys=True)

    def pressure(self) -> str:
        """返回当前压力：normal / compress / urgent / exhausted。"""
        ratio = self.ratio
        if ratio >= 1.0:
            return "exhausted"
        if ratio >= URGENT_THRESHOLD:
            return "urgent"
        if ratio >= NORMAL_THRESHOLD:
            return "compress"
        return "normal"

    def compression_action(self) -> str | None:
        """返回上层应执行的动作，并写入可追踪事件。"""
        action = {"compress": "normal_compress", "urgent": "urgent_trim", "exhausted": "stop"}.get(self.pressure())
        if action:
            with self._lock:
                self._events.append({"event": "compression", "action": action, "ratio": self.ratio})
        return action

    def record_usage(self, kind: str, amount: int, *, metadata: dict[str, Any] | None = None) -> None:
        """记录已发生且无需预留的消耗，仍执行总预算校验。"""
        reservation = self.reserve(kind, amount)
        try:
            self.commit(reservation, amount)
        except Exception:
            self.release(reservation)
            raise
        if metadata:
            with self._lock:
                self._events.append({"event": "usage_metadata", "kind": kind, "metadata": dict(metadata)})

    def record_context_estimate(
        self, by_category: dict[str, int], *, metadata: dict[str, Any] | None = None,
    ) -> None:
        """记录一次 Prompt 估算快照，不计入模型返回的实际 token 消耗。"""
        clean = {}
        for kind, amount in by_category.items():
            kind = self._validate_kind(kind)
            amount = int(amount)
            if amount < 0:
                raise BudgetError("上下文估算不能为负数")
            clean[kind] = amount
        with self._lock:
            snapshot = {
                "by_category": clean,
                "total": sum(clean.values()),
                "metadata": dict(metadata or {}),
            }
            self._context_estimates.append(snapshot)
            self._events.append({"event": "context_estimate", **snapshot})

    def snapshot(self) -> dict[str, Any]:
        """返回 JSON 可序列化快照，不暴露内部可变字典。"""
        with self._lock:
            return {
                "limit": self.limit,
                "unit": self.unit,
                "token_budget": self.token_budget,
                "seconds_budget": self.seconds_budget,
                "tokens": self.tokens,
                "used": self.used,
                "reserved": self.reserved,
                "reserved_tokens": self.reserved_tokens,
                "remaining": self.remaining,
                "remaining_ratio": self.remaining_ratio(),
                "ratio": self.ratio,
                "reason": self.reason(),
                "pressure": self.pressure(),
                "by_category": self.by_category(),
                "spent_by_bucket": dict(self._spent_by_bucket),
                "spent_by_stage": dict(self._spent_by_stage),
                "context_estimates": [dict(item) for item in self._context_estimates],
                "events": [dict(event) for event in self._events],
                "scope": self.scope,
                "parent_scope": self._parent.scope if self._parent is not None else None,
                "merged": self._merged,
            }

    @property
    def events(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(event) for event in self._events]
