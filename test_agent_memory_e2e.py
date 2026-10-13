"""真实 Agent Loop 到模型消息的长期记忆注入验收。"""

import checkpoint_store
import config
import memory_store
import model_client
from contracts import MemoryItem
import agent_loop


def _memory(owner_id, key, content, *, scope="user", scope_id=""):
    return MemoryItem(
        owner_id=owner_id,
        scope=scope,
        scope_id=scope_id,
        kind="semantic" if scope == "user" else "episodic",
        key=key,
        content=content,
        source_type="user_confirmed",
        importance=0.8,
        confidence=1.0,
        tags=["你好"],
    )


def test_agent_run_injects_only_allowed_memories_and_session_wins(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    monkeypatch.setattr(checkpoint_store, "DB_FILE", tmp_path / "runs.db")
    monkeypatch.setattr(config, "REFLEXION_ON", False)

    memory_store.save(_memory("alice", "response_style", "你好时默认简洁回答"))
    memory_store.save(_memory("alice", "language", "你好时使用中文回答"))
    memory_store.save(_memory(
        "alice", "response_style", "你好时本会话需要详细回答",
        scope="session", scope_id="session-current",
    ))
    memory_store.save(_memory(
        "alice", "private_note", "你好时另一会话的秘密",
        scope="session", scope_id="session-other",
    ))
    memory_store.save(_memory("bob", "private_note", "你好时其他用户的秘密"))

    captured = {}

    def fake_chat(messages, *, on_delta=None, **kwargs):
        captured["messages"] = [dict(message) for message in messages]
        return {
            "text": "你好，我会按当前会话要求详细回答。",
            "tokens": 8,
            "seconds": 0.01,
            "tool_calls": [],
        }

    monkeypatch.setattr(model_client, "chat", fake_chat)
    outcome = agent_loop.run(
        "你好", verbose=False, session_id="session-current", owner_id="alice",
    )

    prompt = "\n".join(str(message.get("content") or "") for message in captured["messages"])
    assert outcome["answer"] == "你好，我会按当前会话要求详细回答。"
    assert "你好时本会话需要详细回答" in prompt
    assert "你好时默认简洁回答" not in prompt
    assert "你好时使用中文回答" in prompt
    assert "另一会话的秘密" not in prompt
    assert "其他用户的秘密" not in prompt

    memory_pack = next(
        pack for pack in outcome["context_packs"]
        if any(section["name"] == "memory" for section in pack["sections"])
    )
    memory_section = next(
        section for section in memory_pack["sections"] if section["name"] == "memory"
    )
    assert memory_section["estimated_tokens"] > 0


def test_explicit_memory_request_survives_token_budget_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    monkeypatch.setattr(checkpoint_store, "DB_FILE", tmp_path / "runs.db")
    monkeypatch.setattr(config, "REFLEXION_ON", False)
    monkeypatch.setattr(config, "MAX_TOKENS_BUDGET", 12000)
    text = "请保存一条待审核的长期记忆：本轮 QA 测试期间请使用简体中文回复。这是临时测试偏好，之后会删除。"

    def budget_exhausting_chat(messages, *, on_delta=None, **kwargs):
        return {
            "text": "已经保存到待审核列表。", "tokens": 12000,
            "seconds": 0.01, "tool_calls": [],
        }

    monkeypatch.setattr(model_client, "chat", budget_exhausting_chat)
    outcome = agent_loop.run(
        text, verbose=False, session_id="memory-budget", owner_id="alice",
    )

    assert outcome["stopped_by"] == "budget_guard"
    assert len(outcome["memory_candidate_ids"]) == 1
    pending = memory_store.list_candidates("alice")
    assert [row["id"] for row in pending] == outcome["memory_candidate_ids"]
    assert "已加入待审核记忆" in outcome["answer"]


def test_final_answer_cannot_claim_success_after_last_tool_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    monkeypatch.setattr(checkpoint_store, "DB_FILE", tmp_path / "runs.db")
    monkeypatch.setattr(config, "REFLEXION_ON", False)

    def fake_execute(state, budget, trace, *args, **kwargs):
        state.last_result = "命令已经成功运行，输出为 QA_SHELL_OK。"
        state.last_verdict = "success"
        trace.append({
            "action": "tool", "tool": "mcp__shell__run", "ok": False,
            "error_kind": "tool_error", "result_preview": "[工具执行失败] 命令退出码 1",
        })
        return {
            "text": "命令已经成功运行，输出为 QA_SHELL_OK。",
            "rounds": 1, "stopped_by": "done",
        }

    monkeypatch.setattr(agent_loop, "_execute", fake_execute)
    outcome = agent_loop.run(
        "请在本机终端运行命令 echo QA_SHELL_OK", verbose=False,
        session_id="failed-shell-run", owner_id="alice",
    )

    assert outcome["stopped_by"] == "done"
    assert "QA_SHELL_OK" not in outcome["answer"]
    assert "最后一次工具调用" in outcome["answer"]
    assert "未能确认任务已完成" in outcome["answer"]


def test_final_tool_failure_guard_allows_answer_after_a_later_success():
    answer = "命令已运行，输出为 QA_SHELL_OK。"
    trace = [
        {"action": "tool", "tool": "mcp__shell__run", "ok": False},
        {"action": "tool", "tool": "mcp__shell__run", "ok": True},
    ]

    assert agent_loop._correct_answer_after_tool_failure(answer, trace) == answer


def test_final_tool_failure_guard_preserves_pending_approval_prompt():
    answer = "请先批准终端命令。"
    trace = [{
        "action": "tool", "tool": "mcp__shell__run", "ok": False,
        "status": "approval_required",
    }]

    assert agent_loop._correct_answer_after_tool_failure(
        answer, trace, stopped_by="ask_user",
    ) == answer
