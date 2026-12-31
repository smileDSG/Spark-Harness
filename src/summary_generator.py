"""摘要生成器边界。

默认使用确定性摘要；外部模型通过 callable 注入，失败时回退确定性实现。
这里不绑定具体模型、网络客户端或 Prompt，避免摘要策略侵入 Agent Loop。
"""

from __future__ import annotations

import dataclasses
from typing import Any, Callable, Mapping, Sequence

from context_summary import (
    RollingSummary,
    RollingSummaryBuilder,
    _clip_tokens,
)


class SummaryGenerator:
    def generate(
        self,
        history: Sequence[Mapping[str, Any]] | None,
        *,
        previous: RollingSummary | Mapping[str, Any] | None = None,
        focus: str = "",
    ) -> RollingSummary | Mapping[str, Any] | None:
        raise NotImplementedError


class DeterministicSummaryGenerator(SummaryGenerator):
    def __init__(self, builder: RollingSummaryBuilder | None = None):
        self.builder = builder or RollingSummaryBuilder()

    def generate(self, history, *, previous=None, focus=""):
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

    def generate(self, history, *, previous=None, focus=""):
        try:
            candidate = self.generate_fn(history, previous=previous)
            if candidate is not None:
                return candidate
        except Exception:
            pass
        return self.fallback.generate(history, previous=previous, focus=focus)


SUMMARY_MODEL_PROMPT = """你是会话摘要器。把下面的旧对话合并成一段摘要，供助手在后续轮次回忆早期的约定、事实和未完成事项。

要求：
1. 只保留事实、决定、偏好和未完成事项；不要对话腔，不要评论。
2. 逐条短句；数字、文件名、路径、日期等关键细节保留原文写法，不要改写。
3. 摘要不超过 {max_chars} 字。
4. 直接输出摘要正文，不要标题、不要解释。
{focus_block}{previous_block}
旧对话：
{transcript}"""


class ModelSummaryGenerator(SummaryGenerator):
    """真实模型摘要器（Phase 98）。

    分工：确定性 builder 负责"要不要摘、覆盖到哪、版本/游标簿记"，模型只重写
    text。模型异常或返回空时回退确定性结果（与 CallableSummaryGenerator 同语义），
    因此质量门（summary_quality）与回滚逻辑不需要任何改动就能继续把关。
    """

    def __init__(
        self,
        builder: RollingSummaryBuilder | None = None,
        *,
        chat_fn: Callable[[list[dict[str, str]]], Mapping[str, Any]] | None = None,
        fallback: SummaryGenerator | None = None,
        prompt_template: str = SUMMARY_MODEL_PROMPT,
        on_usage: Callable[[int | None], None] | None = None,
    ):
        self.builder = builder or RollingSummaryBuilder()
        self.chat_fn = chat_fn
        self.fallback = fallback or DeterministicSummaryGenerator(self.builder)
        self.prompt_template = prompt_template
        self.on_usage = on_usage

    @staticmethod
    def _transcript(messages: Sequence[Mapping[str, Any]]) -> str:
        lines = []
        for message in messages:
            who = "用户" if str(message.get("role")) == "user" else "助手"
            lines.append(f"{who}：{str(message.get('content') or '').strip()}")
        return "\n".join(lines)

    def generate(self, history, *, previous=None, focus=""):
        base = self.builder.build(history, previous=previous)
        if base is None:
            return None
        pending = self.builder.pending_messages(history, previous=previous)
        if not pending:
            # 没有新淘汰的消息：沿用确定性路径携带的旧摘要（增量合并的空转分支）。
            return base
        if self.chat_fn is None:
            from model_client import chat as chat_fn  # 延迟导入，保持本模块可独立测试
        else:
            chat_fn = self.chat_fn
        previous_data = (
            previous.to_dict() if isinstance(previous, RollingSummary)
            else dict(previous or {})
        )
        previous_text = str(previous_data.get("text") or "").strip()
        previous_block = (
            f"已有摘要（请在其基础上合并新信息，保留仍然有效的旧条目）：\n{previous_text}\n\n"
            if previous_text else ""
        )
        focus_text = str(focus or "").strip()
        focus_block = (
            "当前任务目标（与目标直接相关的信息优先保留；与目标无关的内容可以压得更狠，"
            f"但数字、文件名、路径、日期等关键细节一律不得丢失）：\n{focus_text}\n\n"
            if focus_text else ""
        )
        max_chars = max(1, self.builder.max_summary_tokens * 2)  # 中文粗略字符上界
        prompt = self.prompt_template.format(
            max_chars=max_chars,
            previous_block=previous_block,
            focus_block=focus_block,
            transcript=self._transcript(pending),
        )
        try:
            turn = chat_fn([{"role": "user", "content": prompt}])
            if self.on_usage is not None:
                self.on_usage(turn.get("tokens"))
            text = str(turn.get("text") or "").strip()
        except Exception:
            return base
        if not text:
            return base
        text = _clip_tokens(text, self.builder.max_summary_tokens)
        return dataclasses.replace(base, text=text, source="model")

