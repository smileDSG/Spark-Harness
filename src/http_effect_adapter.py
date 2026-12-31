"""Provider-neutral HTTP adapter for querying and revoking external effects.

The adapter owns protocol translation only.  A concrete provider supplies a
transport object, while the Agent Loop continues to depend on EffectAdapter.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping, Protocol
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from contracts import ToolAction
from effect_recovery import EffectQueryResult


@dataclass(frozen=True)
class HttpResponse:
    """Small transport response used by tests and provider integrations."""

    status_code: int
    body: Any = None
    headers: Mapping[str, str] | None = None


class HttpTransport(Protocol):
    def request(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, Any] | None,
        timeout_seconds: float,
    ) -> HttpResponse:
        ...


class UrllibHttpTransport:
    """标准库 HTTP transport；认证和 base URL 由调用方显式注入。"""

    def __init__(
        self,
        base_url: str,
        *,
        headers: Mapping[str, str] | None = None,
        max_response_bytes: int = 1_000_000,
    ):
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("base_url 必须是 http(s) URL")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes 必须 >= 1")
        self.base_url = base_url.rstrip("/")
        self.headers = dict(headers or {})
        self.max_response_bytes = max_response_bytes

    def _url(self, path: str) -> str:
        if not path.startswith("/"):
            raise ValueError("HTTP transport path 必须以 / 开头")
        return self.base_url + path

    def _decode_body(self, raw: bytes) -> Any:
        if not raw:
            return None
        text = raw.decode("utf-8", errors="replace")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    def _read_body(self, response) -> Any:
        raw = response.read(self.max_response_bytes + 1)
        if len(raw) > self.max_response_bytes:
            raise ValueError("provider 响应超过大小上限")
        return self._decode_body(raw)

    def request(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, Any] | None,
        timeout_seconds: float,
    ) -> HttpResponse:
        data = None
        request_headers = dict(self.headers)
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        request = Request(
            self._url(path), data=data, headers=request_headers, method=method,
        )
        try:
            with urlopen(request, timeout=timeout_seconds) as response:
                return HttpResponse(
                    int(response.getcode()),
                    self._read_body(response),
                    dict(response.headers.items()),
                )
        except HTTPError as error:
            return HttpResponse(
                int(error.code),
                self._read_body(error),
                dict(error.headers.items()) if error.headers else {},
            )


_STATUS_ALIASES = {
    "success": "succeeded",
    "successful": "succeeded",
    "completed": "succeeded",
    "complete": "succeeded",
    "done": "succeeded",
    "pending": "running",
    "in_progress": "running",
    "processing": "running",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "error": "failed",
    "failure": "failed",
}


class HttpEffectAdapter:
    """Translate a provider's operation endpoints into ``EffectAdapter``.

    The transport is injected deliberately: authentication, base URL, retry
    policy and connection pooling belong to the provider client, not Agent
    state recovery.  ``query_path`` and ``revoke_path`` must contain the
    ``{operation_id}`` placeholder.
    """

    def __init__(
        self,
        transport: HttpTransport,
        *,
        query_path: str = "/operations/{operation_id}",
        revoke_path: str = "/operations/{operation_id}/cancel",
        timeout_seconds: float = 5.0,
    ):
        if not callable(getattr(transport, "request", None)):
            raise TypeError("transport 必须提供 request()")
        if "{operation_id}" not in query_path or "{operation_id}" not in revoke_path:
            raise ValueError("query_path 和 revoke_path 必须包含 {operation_id}")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds 必须 > 0")
        self.transport = transport
        self.query_path = query_path
        self.revoke_path = revoke_path
        self.timeout_seconds = float(timeout_seconds)

    @staticmethod
    def _operation_id(action: ToolAction) -> str:
        return str(action.operation_id or "").strip()

    def _path(self, template: str, operation_id: str) -> str:
        return template.replace("{operation_id}", quote(operation_id, safe=""))

    @staticmethod
    def _body_dict(body: Any) -> dict[str, Any] | None:
        if isinstance(body, Mapping):
            return dict(body)
        if isinstance(body, str):
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                return None
            return dict(parsed) if isinstance(parsed, Mapping) else None
        return None

    @classmethod
    def _provider_result(
        cls, response: HttpResponse, *, operation_id: str, revoke: bool = False,
    ) -> EffectQueryResult:
        status_code = int(response.status_code)
        body = cls._body_dict(response.body)
        if status_code == 404:
            return EffectQueryResult(
                status="not_found",
                summary="provider 未找到该 operation。",
                error_code="operation_not_found",
            )
        if status_code in {408, 425, 429} or status_code >= 500:
            return EffectQueryResult(
                status="unknown",
                summary="provider 暂时无法确认 operation 状态。",
                retryable=True,
                error_code=f"provider_http_{status_code}",
                safe_message="外部操作结果暂无法确认，请稍后查询。",
            )
        if status_code == 409:
            return EffectQueryResult(
                status="unknown",
                summary="provider 返回 operation 冲突，结果暂不确定。",
                error_code="provider_conflict",
                safe_message="外部操作结果暂无法确认。",
            )
        if status_code in {401, 403}:
            return EffectQueryResult(
                status="failed",
                summary="provider 拒绝了 operation 查询。",
                error_code="provider_auth",
                safe_message="没有权限查询外部操作结果。",
            )
        if status_code >= 400:
            return EffectQueryResult(
                status="failed",
                summary="provider 拒绝了 operation 请求。",
                error_code=f"provider_http_{status_code}",
                safe_message="外部操作请求未被 provider 接受。",
            )
        if body is None:
            return EffectQueryResult(
                status="unknown",
                summary="provider 返回了无法解析的 operation 响应。",
                error_code="provider_invalid_json",
                safe_message="无法确认外部操作结果。",
            )

        raw_status = str(body.get("status") or body.get("state") or "").strip().lower()
        normalized = _STATUS_ALIASES.get(raw_status, raw_status)
        if normalized in {"running", "not_started"}:
            return EffectQueryResult(
                status="unknown",
                summary="provider 报告 operation 尚未完成。",
                retryable=True,
                error_code="provider_operation_pending",
                safe_message="外部操作仍在处理中，请稍后查询。",
            )
        if normalized == "not_found":
            return EffectQueryResult(
                status="not_found",
                summary="provider 确认 operation 未生效。",
                error_code="operation_not_found",
            )
        if normalized == "cancelled":
            return EffectQueryResult(
                status="succeeded" if revoke else "failed",
                summary="provider 已确认撤销 operation。" if revoke else "provider 已确认 operation 被取消。",
                error_code="" if revoke else "provider_cancelled",
                safe_message="" if revoke else "外部操作已被取消。",
            )
        if normalized not in {"succeeded", "failed"}:
            return EffectQueryResult(
                status="unknown",
                summary="provider 返回了未知 operation 状态。",
                error_code="provider_unknown_status",
                safe_message="无法确认外部操作结果。",
            )
        return EffectQueryResult(
            status=normalized,
            summary=str(body.get("summary") or body.get("message") or raw_status),
            content=str(body.get("content") or body.get("message") or ""),
            evidence=tuple(str(item) for item in body.get("evidence", []) if item),
            retryable=bool(body.get("retryable", False)),
            error_code=str(body.get("error_code") or ""),
            safe_message=str(body.get("safe_message") or ""),
        )

    @classmethod
    def _transport_error(cls, error: Exception) -> EffectQueryResult:
        return EffectQueryResult(
            status="unknown",
            summary="provider 请求失败，无法确认 operation 状态。",
            retryable=True,
            error_code=type(error).__name__.lower(),
            safe_message="外部操作结果暂无法确认，请稍后查询。",
        )

    def _request(
        self, method: str, template: str, action: ToolAction,
    ) -> EffectQueryResult:
        operation_id = self._operation_id(action)
        if not operation_id:
            return EffectQueryResult(
                status="unknown",
                summary="缺少 operation_id，无法查询外部操作。",
                error_code="missing_operation_id",
                safe_message="缺少外部操作标识，无法安全恢复。",
            )
        body = None
        if method != "GET":
            body = {
                "operation_id": operation_id,
                "action_id": action.id,
                "tool": action.name,
            }
        try:
            response = self.transport.request(
                method,
                self._path(template, operation_id),
                body=body,
                timeout_seconds=self.timeout_seconds,
            )
        except Exception as error:
            return self._transport_error(error)
        if not isinstance(response, HttpResponse):
            return EffectQueryResult(
                status="unknown",
                summary="transport 返回格式无效。",
                error_code="invalid_transport_response",
                safe_message="无法确认外部操作结果。",
            )
        return self._provider_result(
            response, operation_id=operation_id, revoke=method != "GET",
        )

    def query(self, action: ToolAction) -> EffectQueryResult:
        return self._request("GET", self.query_path, action)

    def revoke(self, action: ToolAction) -> EffectQueryResult:
        return self._request("POST", self.revoke_path, action)
