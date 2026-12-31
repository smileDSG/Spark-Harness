"""M06 · Tool Runtime —— 能力、校验、审批和旧工具适配器的唯一执行入口。"""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import threading
import time
from contextvars import copy_context
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from typing import Any, Callable, Literal, Protocol

import tools
from approval_gate import ApprovalGate
from capability_registry import CapabilityRegistry, PolicyName
from contracts import (
    ApprovalDenial,
    ApprovalRequest,
    Capability,
    ToolAction,
    ToolError,
)


ToolExecutionStatus = Literal[
    "executed", "approval_required", "denied", "validation_failed", "timeout", "cancelled"
]
ExecutionDecision = Literal["allow", "ask", "deny"]
ToolExecutor = Callable[..., str]
BeforeExecute = Callable[[], None]
CancelCheck = Callable[[], None]
ConnectorOperationStatus = Literal[
    "not_started", "running", "succeeded", "failed", "cancelled", "unknown",
]


class ToolCancelled(Exception):
    """Connector 主动响应取消 token 时使用的内部控制异常。"""


@dataclass(frozen=True)
class ConnectorOperationSnapshot:
    """外部 connector 对 operation_id 的可查询状态。"""

    operation_id: str
    status: ConnectorOperationStatus
    detail: str = ""


class ConnectorOperationController(Protocol):
    """可选的外部副作用查询/撤销协议。"""

    def query(self, operation_id: str) -> ConnectorOperationSnapshot | dict[str, Any] | str:
        ...

    def cancel(self, operation_id: str) -> ConnectorOperationSnapshot | dict[str, Any] | str:
        ...


class CancellationToken:
    """给 connector 的轻量协作取消信号；不强杀正在运行的 Python 线程。"""

    def __init__(self):
        self._event = threading.Event()
        self.operation_id = ""

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        self._event.set()

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise ToolCancelled("tool execution cancelled")


@dataclass
class ToolExecution:
    """一次 Runtime 决策与执行结果；不拥有 RunState。"""

    status: ToolExecutionStatus
    decision: ExecutionDecision
    result: str = ""
    capability: Capability | None = None
    approval: ApprovalRequest | None = None
    denial: ApprovalDenial | None = None
    error: ToolError | None = None
    error_kind: str | None = None
    duration_seconds: float = 0.0
    truncated: bool = False
    output_tokens: int = 0
    operation_id: str = ""
    attempt: int = 1


def action_fingerprint(action: ToolAction) -> str:
    """返回参数顺序稳定的动作指纹，用于审批恢复和重试识别。"""
    payload = json.dumps(
        {"tool": action.name, "args": action.args, "risk": action.risk},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def stable_operation_id(action: ToolAction) -> str:
    """为同一工具和参数生成跨 action_id 的逻辑操作 ID。"""
    return f"op-{action_fingerprint(action)[:24]}"


def _error(
    code: str,
    message: str,
    *,
    category: str = "validation",
    retryable: bool = False,
    outcome: Literal["not_started", "failed", "unknown", "succeeded"] = "failed",
    retry_after_ms: int | None = None,
) -> ToolError:
    return ToolError(
        category=category,
        code=code,
        retryable=retryable,
        outcome=outcome,
        retry_after_ms=retry_after_ms,
        safe_message=message,
    )


def _schema_type_matches(value, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return True


def _validate_args(capability: Capability, args: dict) -> ToolError | None:
    if not isinstance(args, dict):
        return _error("invalid_arguments", "工具参数必须是 JSON 对象。")
    parameters = capability.spec.parameters or {}
    missing = [
        key for key in capability.spec.required
        if key not in args or args.get(key) is None
    ]
    if missing:
        return _error("missing_arguments", "缺少必要参数：" + "、".join(missing) + "。")
    for name, value in args.items():
        schema = parameters.get(name)
        if not isinstance(schema, dict):
            continue
        expected = schema.get("type")
        if expected and not _schema_type_matches(value, expected):
            return _error("invalid_argument_type", f"参数 {name} 的类型不正确，应为 {expected}。")
        enum = schema.get("enum")
        if enum and value not in enum:
            return _error("invalid_argument_value", f"参数 {name} 的取值不受支持。")
        if isinstance(value, str):
            if "minLength" in schema and len(value) < int(schema["minLength"]):
                return _error("invalid_argument_value", f"参数 {name} 不能太短。")
            if "maxLength" in schema and len(value) > int(schema["maxLength"]):
                return _error("invalid_argument_value", f"参数 {name} 不能太长。")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in schema and value < schema["minimum"]:
                return _error("invalid_argument_value", f"参数 {name} 小于允许范围。")
            if "maximum" in schema and value > schema["maximum"]:
                return _error("invalid_argument_value", f"参数 {name} 超出允许范围。")
    return None


def _classify_adapter_error(message: str) -> ToolError | None:
    if not message.startswith("[工具执行失败]"):
        return None
    detail = message[len("[工具执行失败]"):].strip()
    if "系统锁住" in detail or "文件锁" in detail or "被锁住" in detail:
        return _error("file_locked", "目标文件暂时被占用，可稍后重试。", category="transient", retryable=True, retry_after_ms=100)
    if "429" in detail or "限流" in detail:
        return _error("rate_limited", "工具暂时被限流，可稍后重试。", category="transient", retryable=True, retry_after_ms=500)
    if "超时" in detail or "timeout" in detail.lower():
        return _error("timeout", "工具响应超时，执行结果需要确认。", category="transient", retryable=True, outcome="unknown", retry_after_ms=200)
    if "文件不存在" in detail or "目录不存在" in detail:
        return _error("not_found", "目标文件或目录不存在。", category="resource")
    if "缺少必要参数" in detail or "缺少 path 参数" in detail:
        return _error("missing_arguments", "工具缺少必要参数。")
    if "路径超出允许范围" in detail or "目录超出允许范围" in detail:
        return _error("boundary_violation", "目标路径不在允许范围内。", category="permission")
    if "没有名为" in detail:
        return _error("unknown_tool", "找不到该工具。")
    return _error("tool_error", "工具未能完成操作，请检查参数或工具日志。", category="tool")


def _truncate_output(text: str, max_output_tokens: int) -> tuple[str, bool, int]:
    # 当前项目没有强制 tokenizer；用保守的 4 字符/token 预算，且统一在 Runtime 执行。
    max_chars = max(1, int(max_output_tokens) * 4)
    estimated = max(1, math.ceil(len(text) / 4)) if text else 0
    if len(text) <= max_chars:
        return text, False, estimated
    marker = "\n…（结果过长已截断）"
    if max_chars <= len(marker):
        return text[:max_chars], True, max(1, math.ceil(max_chars / 4))
    keep = max(0, max_chars - len(marker))
    clipped = text[:keep] + marker
    return clipped, True, max(1, math.ceil(len(clipped) / 4))


def _invoke_executor(executor, name: str, args: dict, cancel_token: CancellationToken):
    """兼容旧二参数 executor，同时给新 connector 注入 cancel_token。"""
    try:
        parameters = inspect.signature(executor).parameters.values()
    except (TypeError, ValueError):
        return executor(name, args)
    parameters = list(parameters)
    cancel_parameter = next(
        (parameter for parameter in parameters if parameter.name == "cancel_token"),
        None,
    )
    if cancel_parameter is not None:
        if cancel_parameter.kind == inspect.Parameter.POSITIONAL_ONLY:
            return executor(name, args, cancel_token)
        return executor(name, args, cancel_token=cancel_token)
    if any(parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters):
        return executor(name, args, cancel_token=cancel_token)
    positional = [
        parameter for parameter in parameters
        if parameter.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    if any(parameter.kind == inspect.Parameter.VAR_POSITIONAL for parameter in parameters):
        return executor(name, args, cancel_token)
    if len(positional) >= 3:
        return executor(name, args, cancel_token)
    return executor(name, args)


def _normalize_connector_snapshot(
    operation_id: str, raw: ConnectorOperationSnapshot | dict[str, Any] | str | None,
) -> ConnectorOperationSnapshot:
    if isinstance(raw, ConnectorOperationSnapshot):
        return raw
    if isinstance(raw, str):
        status = raw if raw in {
            "not_started", "running", "succeeded", "failed", "cancelled", "unknown",
        } else "unknown"
        return ConnectorOperationSnapshot(operation_id, status)
    if isinstance(raw, dict):
        value = raw.get("status") or raw.get("state") or "unknown"
        status = value if value in {
            "not_started", "running", "succeeded", "failed", "cancelled", "unknown",
        } else "unknown"
        return ConnectorOperationSnapshot(operation_id, status, str(raw.get("detail") or ""))
    return ConnectorOperationSnapshot(operation_id, "unknown")


def _query_connector_operation(
    controller: ConnectorOperationController | None, operation_id: str,
) -> ConnectorOperationSnapshot | None:
    if controller is None:
        return None
    try:
        return _normalize_connector_snapshot(operation_id, controller.query(operation_id))
    except Exception:
        # 查询系统本身失败不能被解释成“没有副作用”。
        return ConnectorOperationSnapshot(operation_id, "unknown")


def _cancel_connector_operation(
    controller: ConnectorOperationController | None, operation_id: str,
) -> ConnectorOperationSnapshot | None:
    if controller is None:
        return None
    try:
        controller.cancel(operation_id)
    except Exception:
        pass
    return _query_connector_operation(controller, operation_id)


def _effect_outcome(
    snapshot: ConnectorOperationSnapshot | None, *, kind: str, fallback: str,
) -> str:
    if snapshot is None:
        return fallback
    if snapshot.status in {"not_started", "failed", "cancelled"}:
        return "failed"
    if snapshot.status == "succeeded":
        return "succeeded"
    return "unknown"


def _effect_control_message(
    action: str, outcome: str, *, timeout: bool = False,
) -> str:
    """将控制结果翻译成不会掩盖已发生外部副作用的安全文本。"""
    if outcome == "succeeded":
        if action == "cancel":
            return "外部操作已确认完成，取消请求未生效。"
        return "外部操作已确认完成，但本次响应超时。"
    if outcome == "unknown":
        if action == "cancel":
            return "取消请求已发送，但外部操作结果暂无法确认。"
        return "工具响应超时，外部操作结果暂无法确认。"
    if timeout:
        return "工具响应超时，可稍后重试。"
    return "工具执行已取消。"


def _format_effect_control_result(message: str, outcome: str) -> str:
    if outcome == "succeeded":
        return message
    if outcome == "unknown":
        return f"[工具状态未知] {message}"
    return f"[工具执行失败] {message}"


class ToolRuntime:
    """把能力查询、参数校验、审批、超时和旧工具函数收口到一个 Seam。"""

    def __init__(
        self,
        *,
        registry: CapabilityRegistry | None = None,
        gate: ApprovalGate | None = None,
        policy: PolicyName = "legacy",
        executor: ToolExecutor | None = None,
        operation_controller: ConnectorOperationController | None = None,
        max_retries: int = 2,
    ):
        if max_retries < 0:
            raise ValueError("max_retries 必须 >= 0")
        self.registry = registry or CapabilityRegistry(policy=policy)
        self.gate = gate or ApprovalGate(policy=policy)
        self.policy = policy
        self._executor = executor
        self.operation_controller = operation_controller
        self.max_retries = max_retries
        self._retry_counts: dict[str, int] = {}
        self._attempt_counts: dict[str, int] = {}

    def can_parallel(self, action: ToolAction, *, skill: str | None = None) -> bool:
        capability = self.registry.resolve(action.name, policy=self.policy, skill=skill)
        return bool(capability is not None and capability.kind == "read" and capability.approval == "auto")

    def retry_budget_remaining(self, action: ToolAction) -> int:
        """Return the bounded retry allowance left for this logical operation."""
        attempts = self._retry_counts.get(action.operation_id, 0)
        return max(0, self.max_retries - attempts)

    def attempt_number(self, action: ToolAction) -> int:
        """Return the 1-based attempt number for the next execution."""
        if not action.operation_id:
            action.operation_id = f"op-{action.id}"
        return self._attempt_counts.get(action.operation_id, 0) + 1

    def execute(
        self,
        action: ToolAction,
        *,
        skill: str | None = None,
        context: dict | None = None,
        validation_error: ToolError | None = None,
        approval_granted: bool = False,
        before_execute: BeforeExecute | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> ToolExecution:
        """执行一次动作；所有拒绝、审批和校验结果都在底层 Adapter 前返回。"""
        if not action.operation_id:
            action.operation_id = f"op-{action.id}"
        attempt = self._attempt_counts.get(action.operation_id, 0) + 1
        self._attempt_counts[action.operation_id] = attempt

        def make_execution(**kwargs) -> ToolExecution:
            return ToolExecution(
                operation_id=action.operation_id,
                attempt=attempt,
                **kwargs,
            )

        capability = self.registry.resolve(action.name, policy=self.policy, skill=skill)
        if capability is None:
            error = _error("approval_denied", "找不到该工具的能力说明，已拒绝执行。", category="permission", outcome="not_started")
            return make_execution(status="denied", decision="deny", result=f"[工具执行失败] {error.safe_message}", error=error, error_kind=error.code)

        # Provider 传输层的非法 JSON 必须在审批前终止；完整参数校验放在
        # 审批之后，以兼容现有“用户先看到即将执行的写动作”流程。
        if validation_error is not None:
            error = validation_error
            return make_execution(status="validation_failed", decision="deny", result=f"[工具执行失败] {error.safe_message}", capability=capability, error=error, error_kind=error.code)

        decision = self.gate.check(action, capability, context=context, approved=approval_granted)
        if isinstance(decision, ApprovalRequest):
            error = _error("approval_required", decision.preview, category="approval", outcome="not_started")
            return make_execution(status="approval_required", decision="ask", capability=capability, approval=decision, error=error, error_kind=error.code)
        if isinstance(decision, ApprovalDenial):
            error = _error(decision.code, decision.reason, category="permission", outcome="not_started")
            return make_execution(status="denied", decision="deny", result=f"[工具执行失败] {error.safe_message}", capability=capability, denial=decision, error=error, error_kind=error.code)

        error = _validate_args(capability, action.args)
        if error is not None:
            return make_execution(status="validation_failed", decision="deny", result=f"[工具执行失败] {error.safe_message}", capability=capability, error=error, error_kind=error.code)

        if before_execute is not None:
            try:
                before_execute()
            except Exception:
                error = _error("before_execute_failed", "工具执行前的状态登记失败，未调用工具。", category="runtime", outcome="not_started")
                return make_execution(status="denied", decision="deny", result=f"[工具执行失败] {error.safe_message}", capability=capability, error=error, error_kind=error.code)

        started = time.perf_counter()
        executor = self._executor or tools.run_tool
        pool = ThreadPoolExecutor(max_workers=1)
        cancel_token = CancellationToken()
        cancel_token.operation_id = action.operation_id
        context = copy_context()
        future = pool.submit(
            context.run, _invoke_executor, executor, action.name,
            dict(action.args), cancel_token,
        )
        timed_out = False
        cancelled = False
        cancel_completed = False
        adapter_error = None
        raw_result = ""
        connector_snapshot = None
        try:
            deadline = time.perf_counter() + capability.timeout_seconds
            while True:
                if cancel_check is not None:
                    try:
                        cancel_check()
                    except ToolCancelled:
                        cancelled = True
                        cancel_token.cancel()
                        connector_snapshot = _cancel_connector_operation(
                            self.operation_controller, action.operation_id,
                        )
                        try:
                            future.result(timeout=0.25)
                            cancel_completed = True
                        except FutureTimeoutError:
                            pass
                        except BaseException:
                            cancel_completed = True
                        break
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    timed_out = True
                    future.cancel()
                    connector_snapshot = _cancel_connector_operation(
                        self.operation_controller, action.operation_id,
                    )
                    break
                try:
                    raw_result = future.result(timeout=min(0.05, remaining))
                    break
                except FutureTimeoutError:
                    continue
                except ToolCancelled:
                    cancelled = True
                    cancel_completed = True
                    break
                except Exception as err:
                    adapter_error = err
                    break
        finally:
            # 超时或不协作的取消只能停止等待，不能强杀已经进入 Adapter 的线程。
            pool.shutdown(
                wait=not timed_out and (not cancelled or cancel_completed),
                cancel_futures=True,
            )

        if cancelled:
            snapshot = connector_snapshot or _query_connector_operation(
                self.operation_controller, action.operation_id,
            )
            outcome = _effect_outcome(
                snapshot,
                kind=capability.kind,
                fallback="unknown" if capability.kind != "read" else "failed",
            )
            error = _error(
                "cancelled", _effect_control_message("cancel", outcome),
                category="control", outcome=outcome,
            )
            result = _format_effect_control_result(error.safe_message, outcome)
        elif timed_out:
            snapshot = connector_snapshot or _query_connector_operation(
                self.operation_controller, action.operation_id,
            )
            outcome = _effect_outcome(
                snapshot,
                kind=capability.kind,
                fallback="unknown" if capability.kind != "read" else "failed",
            )
            error = _error(
                "timeout", _effect_control_message("timeout", outcome, timeout=True),
                category="transient", retryable=outcome == "failed", outcome=outcome,
                retry_after_ms=200,
            )
            result = _format_effect_control_result(error.safe_message, outcome)
        elif adapter_error is not None:
            outcome = "unknown" if capability.kind != "read" else "failed"
            error = _error("tool_exception", "工具内部异常，结果无法安全确认。" if outcome == "unknown" else "工具内部异常，请稍后重试。", category="tool", outcome=outcome)
            result = f"[工具执行失败] {error.safe_message}"
        else:
            result = str(raw_result or "")
            error = _classify_adapter_error(result)
            if error is not None and error.retryable:
                attempts = self._retry_counts.get(action.operation_id, 0)
                if attempts >= self.max_retries:
                    error = error.model_copy(update={"code": "retry_budget_exhausted", "retryable": False, "safe_message": "工具重试额度已用尽，请换一种路径或稍后再试。", "retry_after_ms": None})
                else:
                    self._retry_counts[action.operation_id] = attempts + 1
            elif error is None:
                self._retry_counts.pop(action.operation_id, None)
            if error is not None and self.policy == "strict":
                result = f"[工具执行失败] {error.safe_message}"

        duration = round(time.perf_counter() - started, 4)
        result, truncated, output_tokens = _truncate_output(result, capability.max_output_tokens)
        if cancelled:
            return make_execution(status="cancelled", decision="allow", result=result, capability=capability, error=error, error_kind=error.code, duration_seconds=duration, truncated=truncated, output_tokens=output_tokens)
        if timed_out:
            return make_execution(status="timeout", decision="allow", result=result, capability=capability, error=error, error_kind=error.code if error else "timeout", duration_seconds=duration, truncated=truncated, output_tokens=output_tokens)
        return make_execution(status="executed", decision="allow", result=result, capability=capability, error=error, error_kind=error.code if error else None, duration_seconds=duration, truncated=truncated, output_tokens=output_tokens)

    def execute_many(
        self,
        actions: list[ToolAction],
        *,
        skill: str | None = None,
        context: dict | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> list[ToolExecution]:
        """并行执行一批明确独立的低风险只读动作；其他动作保持串行。"""
        if len(actions) < 2 or not all(self.can_parallel(action, skill=skill) for action in actions):
            return [self.execute(action, skill=skill, context=context, cancel_check=cancel_check) for action in actions]
        with ThreadPoolExecutor(max_workers=len(actions)) as pool:
            futures = [
                pool.submit(
                    copy_context().run, self.execute, action, skill=skill,
                    context=context, cancel_check=cancel_check,
                )
                for action in actions
            ]
            return [future.result() for future in futures]
