"""Connector effect query/revoke contract and Agent Loop recovery tests."""

from pathlib import Path
from tempfile import TemporaryDirectory

import agent_loop
import checkpoint_store
import config
import model_client
from contracts import ModeDecision, RunState, ToolAction
from effect_recovery import EffectQueryResult, EffectRecoveryRegistry


class _Adapter:
    def __init__(self, query_result):
        self.query_result = query_result
        self.queried = []
        self.revoked = []

    def query(self, action):
        self.queried.append(action.operation_id)
        return self.query_result

    def revoke(self, action):
        self.revoked.append(action.operation_id)
        return EffectQueryResult(status="succeeded", summary="已撤销")


def test_registry_routes_query_and_revoke_by_tool():
    adapter = _Adapter(EffectQueryResult(
        status="succeeded", summary="已确认", evidence=("provider:123",),
    ))
    registry = EffectRecoveryRegistry()
    registry.register("external_write", adapter)
    action = ToolAction(
        id="effect-1", operation_id="op-effect-1", name="external_write",
    )

    queried = registry.query(action)
    revoked = registry.revoke(action)
    assert queried.status == "succeeded"
    assert revoked.status == "succeeded"
    assert adapter.queried == ["op-effect-1"]
    assert adapter.revoked == ["op-effect-1"]
    assert registry.describe() == ["external_write"]


def test_adapter_exception_is_safe_unknown():
    class BrokenAdapter(_Adapter):
        def query(self, action):
            raise RuntimeError("provider unavailable")

    registry = EffectRecoveryRegistry()
    registry.register("external_write", BrokenAdapter(EffectQueryResult(status="unknown")))
    result = registry.query(ToolAction(
        id="effect-2", operation_id="op-effect-2", name="external_write",
    ))
    assert result.status == "unknown"


def test_agent_loop_auto_resolves_definitive_connector_query():
    old_db = checkpoint_store.DB_FILE
    old_chat = model_client.chat
    old_reflexion = config.REFLEXION_ON
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        config.REFLEXION_ON = False
        action = ToolAction(
            id="external-write",
            operation_id="op-external-write",
            name="external_write",
            args={"value": "x"},
            risk="high",
        )
        checkpoint_store.save_checkpoint(RunState(
            run_id="run-adapter-recovery",
            session_id="session-adapter",
            status="running",
            goal="确认外部写入",
            mode_decision=ModeDecision(mode="react", needs_tools=True),
            pending_action=action,
            pending_tools=[action],
            state_version=2,
        ))
        adapter = _Adapter(EffectQueryResult(
            status="succeeded",
            summary="provider 已确认写入",
            evidence=("provider:operation-7",),
        ))
        registry = EffectRecoveryRegistry()
        registry.register("external_write", adapter)
        model_client.chat = lambda *args, **kwargs: {
            "text": "已根据 provider 查询结果恢复。",
            "tool_calls": [],
            "tokens": 1,
            "seconds": 0.01,
        }
        try:
            outcome = agent_loop.run(
                "继续",
                resume_run_id="run-adapter-recovery",
                session_id="session-adapter",
                verbose=False,
                effect_recovery=registry,
            )
            restored = checkpoint_store.load_checkpoint("run-adapter-recovery")
        finally:
            config.REFLEXION_ON = old_reflexion
            model_client.chat = old_chat
            checkpoint_store.DB_FILE = old_db

    assert adapter.queried == ["op-external-write"]
    assert outcome["stopped_by"] != "ask_user"
    assert restored.action_ids_completed == ["external-write"]
    assert restored.pending_tools == []


if __name__ == "__main__":
    test_registry_routes_query_and_revoke_by_tool()
    test_adapter_exception_is_safe_unknown()
    test_agent_loop_auto_resolves_definitive_connector_query()
    print("3 passed")
