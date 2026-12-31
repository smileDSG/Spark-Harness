"""M02 · 上下文策略与最终消息校验。

策略决定一次请求可用的有效上限和压力级别；校验器只报告违规，不负责
偷偷修改 Prompt。这样压缩算法可以迭代，预算安全边界仍有一个稳定入口。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from math import floor
from typing import Any, Mapping, Sequence

from contracts import PromptContextPack


@dataclass(frozen=True)
class ContextPolicy:
    """一次模型调用的上下文预算策略。

    ``total_budget`` 是模型窗口预算；``safety_margin`` 为序列化、供应商
    包装和估算误差预留的安全余量。Builder 实际只能使用 ``input_budget``。
    """

    total_budget: int
    output_reserve: int
    safety_margin: int = 0
    soft_limit_ratio: float = 0.80
    urgent_limit_ratio: float = 0.95
    required_sections: tuple[str, ...] = ("system", "goal")
    minimum_section_tokens: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.total_budget <= 0:
            raise ValueError("上下文总预算必须大于 0")
        if self.output_reserve < 0 or self.safety_margin < 0:
            raise ValueError("输出预留和安全余量不能为负数")
        if self.output_reserve + self.safety_margin >= self.total_budget:
            raise ValueError("输出预留和安全余量必须小于上下文总预算")
        if not 0 < self.soft_limit_ratio < self.urgent_limit_ratio < 1:
            raise ValueError("压力阈值必须满足 0 < soft < urgent < 1")
        if len(set(self.required_sections)) != len(self.required_sections):
            raise ValueError("required_sections 不能重复")
        for name, amount in self.minimum_section_tokens.items():
            if not name or int(amount) < 0:
                raise ValueError("最小分段预算非法")

    @classmethod
    def from_profile(cls, profile: str) -> "ContextPolicy":
        """返回可复现的 3k/4k/6k 压力测试档位。"""
        profiles = {
            "3k": (3000, 512, 256),
            "4k": (4000, 768, 320),
            "6k": (6000, 1024, 480),
        }
        key = str(profile).strip().lower()
        if key not in profiles:
            raise ValueError(f"不支持的上下文档位：{profile}")
        total, output, safety = profiles[key]
        return cls(
            total_budget=total,
            output_reserve=output,
            safety_margin=safety,
            minimum_section_tokens={"system": 1, "goal": 1},
        )

    @property
    def effective_limit(self) -> int:
        """扣除安全余量后，PromptPack 可占用的硬上限。"""
        return self.total_budget - self.safety_margin

    @property
    def input_budget(self) -> int:
        """扣除输出预留和安全余量后的输入额度。"""
        return self.effective_limit - self.output_reserve

    @property
    def soft_limit(self) -> int:
        return floor(self.effective_limit * self.soft_limit_ratio)

    @property
    def urgent_limit(self) -> int:
        return floor(self.effective_limit * self.urgent_limit_ratio)

    def pressure(self, estimated_tokens: int) -> str:
        if estimated_tokens > self.effective_limit:
            return "exhausted"
        if estimated_tokens >= self.urgent_limit:
            return "urgent"
        if estimated_tokens >= self.soft_limit:
            return "compress"
        return "normal"


@dataclass(frozen=True)
class ContextValidationResult:
    """上下文校验结果，适合写入 trace 或测试报告。"""

    valid: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    total_estimated_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "total_estimated_tokens": self.total_estimated_tokens,
        }


class ContextValidator:
    """校验最终 PromptPack 和可选的真实 messages。"""

    def __init__(self, policy: ContextPolicy):
        self.policy = policy

    def validate(
        self,
        pack: PromptContextPack,
        *,
        messages: Sequence[Mapping[str, Any]] | None = None,
        required_evidence: Sequence[str] | None = None,
        required_sections: Sequence[str] | None = None,
    ) -> ContextValidationResult:
        errors: list[str] = []
        warnings: list[str] = []
        sections = list(pack.sections)
        names = [section.name for section in sections]
        if len(names) != len(set(names)):
            errors.append("ContextPack 分段名称重复")

        by_name = {section.name: section for section in sections}
        for name in (
            tuple(required_sections)
            if required_sections is not None
            else self.policy.required_sections
        ):
            section = by_name.get(name)
            if section is None or not section.messages:
                errors.append(f"缺少必需上下文段：{name}")

        for name, minimum in self.policy.minimum_section_tokens.items():
            section = by_name.get(name)
            if section is not None and section.messages and section.estimated_tokens < minimum:
                errors.append(f"上下文段 {name} 低于最小预算 {minimum}")

        calculated = pack.output_reserve + sum(
            section.estimated_tokens for section in sections
        )
        if pack.total_estimated_tokens != calculated:
            errors.append(
                f"ContextPack 总量不一致：声明 {pack.total_estimated_tokens}，计算 {calculated}"
            )
        if pack.output_reserve != self.policy.output_reserve:
            errors.append(
                f"输出预留不匹配：pack={pack.output_reserve}，策略={self.policy.output_reserve}"
            )
        if pack.total_estimated_tokens > self.policy.effective_limit:
            errors.append(
                f"上下文超过有效硬上限 {self.policy.effective_limit}："
                f"{pack.total_estimated_tokens}"
            )
        if pack.total_estimated_tokens >= self.policy.soft_limit:
            warnings.append(f"上下文压力：{self.policy.pressure(pack.total_estimated_tokens)}")

        if messages is not None:
            self._validate_tool_protocol(messages, errors)
            all_text = "\n".join(
                json.dumps(dict(message), ensure_ascii=False, default=str)
                for message in messages
            )
            for evidence in required_evidence or ():
                if evidence and evidence not in all_text:
                    errors.append(f"必要证据未保留：{evidence}")

        return ContextValidationResult(
            valid=not errors,
            errors=tuple(errors),
            warnings=tuple(warnings),
            total_estimated_tokens=pack.total_estimated_tokens,
        )

    @staticmethod
    def _validate_tool_protocol(
        messages: Sequence[Mapping[str, Any]], errors: list[str]
    ) -> None:
        call_ids: set[str] = set()
        result_ids: set[str] = set()
        for message in messages:
            role = message.get("role")
            if role == "assistant":
                for call in message.get("tool_calls") or []:
                    call_id = str(call.get("id") or "")
                    if not call_id:
                        errors.append("assistant tool_call 缺少 id")
                    elif call_id in call_ids:
                        errors.append(f"assistant tool_call id 重复：{call_id}")
                    else:
                        call_ids.add(call_id)
            elif role == "tool":
                call_id = str(message.get("tool_call_id") or "")
                if not call_id:
                    errors.append("tool 消息缺少 tool_call_id")
                elif call_id not in call_ids:
                    errors.append(f"tool_call_id 没有对应 assistant 调用：{call_id}")
                elif call_id in result_ids:
                    errors.append(f"tool_call_id 重复返回：{call_id}")
                else:
                    result_ids.add(call_id)
        missing = call_ids - result_ids
        if missing:
            errors.append("assistant tool_call 缺少结果：" + ", ".join(sorted(missing)))

    def validate_or_raise(
        self,
        pack: PromptContextPack,
        *,
        messages: Sequence[Mapping[str, Any]] | None = None,
        required_evidence: Sequence[str] | None = None,
        required_sections: Sequence[str] | None = None,
    ) -> ContextValidationResult:
        result = self.validate(
            pack,
            messages=messages,
            required_evidence=required_evidence,
            required_sections=required_sections,
        )
        if not result.valid:
            raise ValueError("上下文校验失败：" + "；".join(result.errors))
        return result
