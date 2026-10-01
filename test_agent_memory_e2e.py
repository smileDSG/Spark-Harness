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
