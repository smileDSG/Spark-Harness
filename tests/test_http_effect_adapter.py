from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from contracts import ToolAction
from http_effect_adapter import HttpEffectAdapter, HttpResponse, UrllibHttpTransport


class _Transport:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def request(self, method, path, *, body, timeout_seconds):
        self.calls.append((method, path, body, timeout_seconds))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class _ProviderHandler(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, format, *args):
        return

    def _send(self, status, body):
        encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self):
        self.__class__.seen.append(("GET", self.path, dict(self.headers)))
        if self.path == "/operations/op-real":
            self._send(200, {"status": "completed", "summary": "真实 HTTP 已确认"})
            return
        if self.path == "/operations/op-large":
            self._send(200, {"status": "completed", "content": "x" * 500})
            return
        self._send(404, {"status": "not_found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        self.__class__.seen.append(("POST", self.path, json.loads(raw)))
        self._send(200, {"status": "cancelled", "summary": "已撤销"})


def _serve_provider():
    _ProviderHandler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ProviderHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _action(operation_id="op/a 1"):
    return ToolAction(
        id="action-1", operation_id=operation_id, name="external_write",
        args={"value": "x"}, risk="high",
    )


def test_query_maps_success_and_escapes_operation_id():
    transport = _Transport(HttpResponse(
        200, {"status": "completed", "summary": "已写入", "evidence": ["p:1"]},
    ))
    adapter = HttpEffectAdapter(transport, timeout_seconds=2)

    result = adapter.query(_action())

    assert result.status == "succeeded"
    assert result.evidence == ("p:1",)
    assert transport.calls == [("GET", "/operations/op%2Fa%201", None, 2.0)]


def test_query_404_is_definitive_not_found():
    result = HttpEffectAdapter(_Transport(HttpResponse(404))).query(_action("op-404"))

    assert result.status == "not_found"
    assert result.retryable is False


def test_query_transient_http_error_is_unknown_and_retryable():
    result = HttpEffectAdapter(_Transport(HttpResponse(503))).query(_action("op-503"))

    assert result.status == "unknown"
    assert result.retryable is True
    assert result.error_code == "provider_http_503"


def test_query_malformed_success_response_is_unknown():
    result = HttpEffectAdapter(_Transport(HttpResponse(200, "not-json"))).query(_action())

    assert result.status == "unknown"
    assert result.error_code == "provider_invalid_json"


def test_revoke_sends_operation_identity_and_maps_success():
    transport = _Transport(HttpResponse(202, {"status": "accepted", "summary": "撤销已受理"}))
    adapter = HttpEffectAdapter(transport)

    result = adapter.revoke(_action("op-revoke"))

    assert result.status == "unknown"
    assert transport.calls == [(
        "POST", "/operations/op-revoke/cancel",
        {"operation_id": "op-revoke", "action_id": "action-1", "tool": "external_write"},
        5.0,
    )]


def test_revoke_cancelled_response_confirms_revoke_success():
    result = HttpEffectAdapter(
        _Transport(HttpResponse(200, {"status": "cancelled", "summary": "已撤销"}))
    ).revoke(_action("op-revoke-done"))

    assert result.status == "succeeded"
    assert result.error_code == ""


def test_query_cancelled_response_is_failed_without_false_success():
    result = HttpEffectAdapter(
        _Transport(HttpResponse(200, {"status": "cancelled", "summary": "已取消"}))
    ).query(_action("op-query-cancelled"))

    assert result.status == "failed"
    assert result.error_code == "provider_cancelled"


def test_query_running_is_unknown_not_failed():
    result = HttpEffectAdapter(
        _Transport(HttpResponse(200, {"status": "running"}))
    ).query(_action("op-running"))

    assert result.status == "unknown"
    assert result.retryable is True


def test_query_not_started_is_unknown_and_pending():
    result = HttpEffectAdapter(
        _Transport(HttpResponse(200, {"status": "not_started"}))
    ).query(_action("op-not-started"))

    assert result.status == "unknown"
    assert result.error_code == "provider_operation_pending"


def test_conflict_is_unknown_without_claiming_failure():
    result = HttpEffectAdapter(_Transport(HttpResponse(409))).query(_action("op-conflict"))

    assert result.status == "unknown"
    assert result.retryable is False


def test_auth_failure_is_non_retryable():
    result = HttpEffectAdapter(_Transport(HttpResponse(403))).query(_action("op-auth"))

    assert result.status == "failed"
    assert result.retryable is False
    assert result.error_code == "provider_auth"


def test_transport_failure_is_unknown():
    result = HttpEffectAdapter(_Transport(ConnectionError("offline"))).query(_action("op-net"))

    assert result.status == "unknown"
    assert result.retryable is True


def test_missing_operation_id_does_not_call_transport():
    transport = _Transport(HttpResponse(200, {"status": "succeeded"}))
    result = HttpEffectAdapter(transport).query(_action(""))

    assert result.status == "unknown"
    assert result.error_code == "missing_operation_id"
    assert transport.calls == []


def test_urllib_transport_executes_real_local_http_query_and_revoke():
    server, thread = _serve_provider()
    try:
        transport = UrllibHttpTransport(
            f"http://127.0.0.1:{server.server_port}",
            headers={"Authorization": "Bearer test-token"},
        )
        adapter = HttpEffectAdapter(transport)

        queried = adapter.query(_action("op-real"))
        revoked = adapter.revoke(_action("op-real"))

        assert queried.status == "succeeded"
        assert revoked.status == "succeeded"
        assert _ProviderHandler.seen[0][0:2] == ("GET", "/operations/op-real")
        assert _ProviderHandler.seen[0][2]["Authorization"] == "Bearer test-token"
        assert _ProviderHandler.seen[1] == (
            "POST", "/operations/op-real/cancel",
            {"operation_id": "op-real", "action_id": "action-1", "tool": "external_write"},
        )
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_urllib_transport_enforces_response_size_limit():
    server, thread = _serve_provider()
    try:
        adapter = HttpEffectAdapter(UrllibHttpTransport(
            f"http://127.0.0.1:{server.server_port}", max_response_bytes=32,
        ))
        result = adapter.query(_action("op-large"))

        assert result.status == "unknown"
        assert result.retryable is True
    finally:
        server.shutdown()
        thread.join(timeout=2)


if __name__ == "__main__":
    test_query_maps_success_and_escapes_operation_id()
    test_query_404_is_definitive_not_found()
    test_query_transient_http_error_is_unknown_and_retryable()
    test_query_malformed_success_response_is_unknown()
    test_revoke_sends_operation_identity_and_maps_success()
    test_revoke_cancelled_response_confirms_revoke_success()
    test_query_cancelled_response_is_failed_without_false_success()
    test_query_running_is_unknown_not_failed()
    test_query_not_started_is_unknown_and_pending()
    test_conflict_is_unknown_without_claiming_failure()
    test_urllib_transport_executes_real_local_http_query_and_revoke()
    test_urllib_transport_enforces_response_size_limit()
    test_auth_failure_is_non_retryable()
    test_transport_failure_is_unknown()
    test_missing_operation_id_does_not_call_transport()
    print("15 passed")
