"""摘要生成器边界。

默认使用确定性摘要；外部模型通过 callable 注入，失败时回退确定性实现。
这里不绑定具体模型、网络客户端或 Prompt，避免摘要策略侵入 Agent Loop。
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from context_summary import RollingSummary, RollingSummaryBuilder


class SummaryGenerator:
    def generate(
        self,
        history: Sequence[Mapping[str, Any]] | None,
        *,
        previous: RollingSummary | Mapping[str, Any] | None = None,
    ) -> RollingSummary | Mapping[str, Any] | None:
        raise NotImplementedError


class DeterministicSummaryGenerator(SummaryGenerator):
    def __init__(self, builder: RollingSummaryBuilder | None = None):
        self.builder = builder or RollingSummaryBuilder()

    def generate(self, history, *, previous=None):
        return self.builder.build(history, previous=previous)


class CallableSummaryGenerator(SummaryGenerator):
    """把模型调用限制在一个可测试的 callable 边界内。"""

    def __init__(
        self,
        generate_fn: Callable[..., RollingSummary | Mapping[str, Any] | None],
        *,
        fallback: SummaryGenerator | None = None,
    ):
        self.generate_fn = generate_fn
        self.fallback = fallback or DeterministicSummaryGenerator()

    def generate(self, history, *, previous=None):
        try:
            candidate = self.generate_fn(history, previous=previous)
            if candidate is not None:
                return candidate
        except Exception:
            pass
        return self.fallback.generate(history, previous=previous)

