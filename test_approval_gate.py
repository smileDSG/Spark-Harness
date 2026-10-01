"""Approval Gate 的确定性测试；不调用真实工具。"""

from approval_gate import ApprovalGate
from capability_registry import resolve
from contracts import ApprovalDecision, ApprovalDenial, ApprovalRequest, ToolAction


def test_legacy_gate_keeps_existing_read_and_write_behavior():
    gate = ApprovalGate(policy="legacy")
    for name, args in (("read_file", {"path": "a.md"}), ("edit_file", {"path": "a.md"})):
        action = ToolAction(id=f"a-{name}", name=name, args=args)
        result = gate.check(action, resolve(name, policy="legacy"))
        assert result is None


def test_strict_read_is_auto_allowed():
    gate = ApprovalGate(policy="strict")
    action = ToolAction(id="read-1", name="read_file", args={"path": "a.md"})
    assert gate.check(action, resolve("read_file", policy="strict")) is None


def test_strict_write_returns_serializable_request():
    gate = ApprovalGate(policy="strict", request_id_factory=lambda: "approval-1")
    action = ToolAction(id="write-1", name="edit_file", args={"path": "a.md"})
    result = gate.check(action, resolve("edit_file", policy="strict"))
    assert isinstance(result, ApprovalRequest)
    assert result.id == "approval-1"
    assert result.action == "write"
    assert result.target == "a.md"
    assert result.to_dict()["extra"]["action_id"] == "write-1"


def test_denied_capability_returns_explicit_result_before_execution():
    gate = ApprovalGate(policy="strict")
    action = ToolAction(id="x-1", name="unknown", args={})
    capability = resolve("unknown", policy="strict")
    assert capability is None
    # 没有能力说明时，Gate 必须拒绝，不能把 None 当成允许。
    denial = gate.check(action, capability)
    assert isinstance(denial, ApprovalDenial)
    assert denial.code == "approval_denied"


def test_approval_resolution_consumes_pending_request():
    gate = ApprovalGate(policy="strict", request_id_factory=lambda: "approval-2")
    action = ToolAction(id="write-2", name="append_file", args={"path": "a.md"})
    request = gate.check(action, resolve("append_file", policy="strict"))
    assert isinstance(request, ApprovalRequest)
    assert [item.id for item in gate.pending()] == ["approval-2"]
    assert gate.resolve(ApprovalDecision(request_id="approval-2", decision="allow")) == request
    assert gate.pending() == []


if __name__ == "__main__":
    test_legacy_gate_keeps_existing_read_and_write_behavior()
    test_strict_read_is_auto_allowed()
    test_strict_write_returns_serializable_request()
    test_denied_capability_returns_explicit_result_before_execution()
    test_approval_resolution_consumes_pending_request()
    print("5 passed")
