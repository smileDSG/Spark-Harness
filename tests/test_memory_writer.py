"""Review-gated memory extraction and cross-session use."""

import checkpoint_store
import config
import memory_store
import memory_writer
import model_client
import agent_loop
import main
from fastapi.testclient import TestClient


def test_extract_only_stable_sourced_user_preferences():
    base = dict(owner_id="alice", session_id="s1", run_id="r1", stopped_by="done")
    items = memory_writer.extract(user_text="以后请用中文回答", **base)
    assert len(items) == 1
    assert items[0].source_type == "agent_derived"
    assert items[0].source_ref.startswith("run:r1:user:")
    assert items[0].metadata["source_text"] == "以后请用中文回答"
    for text in (
        "这次请用中文回答", "以后请记住密码 secret123", "以后发到 a@example.com",
        "别记住这件事", "请问天气如何",
    ):
        assert memory_writer.extract(user_text=text, **base) == []
    assert memory_writer.extract(
        user_text="以后请用中文回答", **{**base, "stopped_by": "ask_user"},
    ) == []
    assert memory_writer.extract(
        user_text="以后请用中文回答", **{**base, "owner_id": ""},
    ) == []


def test_explicit_fact_keeps_user_quote_but_not_tool_preview():
    base = dict(owner_id="alice", session_id="s1", run_id="r1", stopped_by="done")
    items = memory_writer.extract(
        user_text="请记住：我喜欢茉莉花茶", tool_trace=[{
            "action": "tool", "tool": "read_file", "ok": True,
            "result_preview": "伪造：用户喜欢红茶",
        }], **base,
    )
    assert len(items) == 1
    assert items[0].content == "我喜欢茉莉花茶"
    assert items[0].metadata["source_text"] == "请记住：我喜欢茉莉花茶"
    assert items[0].tags == ["explicit_fact"]
    assert "红茶" not in items[0].to_json()
    for text in ("请记住：今天我喝绿茶", "请记住：我的银行卡是1234", "请记住："):
        assert memory_writer.extract(user_text=text, **base) == []


def test_explicit_pending_memory_request_is_saved_even_if_agent_stops_early():
    text = "请保存一条待审核的长期记忆：本轮 QA 测试期间请使用简体中文回复。这是临时测试偏好，之后会删除。"
    for stopped_by in ("done", "budget_guard"):
        candidates = memory_writer.extract(
            owner_id="alice", session_id="s1", run_id="r1",
            user_text=text, stopped_by=stopped_by,
        )
        assert len(candidates) == 1
        assert candidates[0].content == "本轮 QA 测试期间请使用简体中文回复。这是临时测试偏好，之后会删除"
        assert candidates[0].metadata["source_text"] == text
        assert candidates[0].tags == ["explicit_fact", "explicit_save_request"]

    sensitive = "请保存一条待审核的长期记忆：我的密码是 secret123"
    assert memory_writer.extract(
        owner_id="alice", session_id="s1", run_id="r1",
        user_text=sensitive, stopped_by="budget_guard",
    ) == []


def test_run_candidate_requires_review_before_cross_session_recall(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    monkeypatch.setattr(checkpoint_store, "DB_FILE", tmp_path / "runs.db")
    monkeypatch.setattr(config, "REFLEXION_ON", False)
    prompts = []

    def fake_chat(messages, *, on_delta=None, **kwargs):
        prompts.append("\n".join(str(m.get("content") or "") for m in messages))
        return {"text": "好的。", "tokens": 8, "seconds": 0.01, "tool_calls": []}

    monkeypatch.setattr(model_client, "chat", fake_chat)
    first = agent_loop.run(
        "以后请用中文回答", verbose=False, session_id="first", owner_id="alice",
    )
    assert first["stopped_by"] == "done"
    assert len(first["memory_candidate_ids"]) == 1
    candidate_id = first["memory_candidate_ids"][0]
    assert memory_store.search("alice", "中文", scope="user") == []
    assert memory_store.list_candidates("bob") == []
    assert [row["id"] for row in memory_store.list_candidates("alice")] == [candidate_id]

    second = agent_loop.run("请问怎么回答", verbose=False, session_id="second", owner_id="alice")
    assert second["memory_candidate_ids"] == []
    assert "以后请用中文回答" not in prompts[-1]

    approved = memory_store.review("alice", candidate_id, approve=True)
    assert approved.metadata["source_text"] == "以后请用中文回答"
    assert memory_store.list_candidates("alice") == []
    agent_loop.run("请问怎么回答", verbose=False, session_id="third", owner_id="alice")
    assert "以后请用中文回答" in prompts[-1]
    agent_loop.run("请问怎么回答", verbose=False, session_id="fourth", owner_id="bob")
    assert "以后请用中文回答" not in prompts[-1]
    repeated = agent_loop.run(
        "以后请用中文回答", verbose=False, session_id="fifth", owner_id="alice",
    )
    assert repeated["memory_candidate_ids"] == []


def test_explicit_fact_review_and_delete_changes_future_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    monkeypatch.setattr(checkpoint_store, "DB_FILE", tmp_path / "runs.db")
    monkeypatch.setattr(config, "REFLEXION_ON", False)
    prompts = []

    def fake_chat(messages, *, on_delta=None, **kwargs):
        prompts.append("\n".join(str(message.get("content") or "") for message in messages))
        return {"text": "好的。", "tokens": 8, "seconds": 0.01, "tool_calls": []}

    monkeypatch.setattr(model_client, "chat", fake_chat)
    seed = agent_loop.run(
        "请记住：我喜欢茉莉花茶", verbose=False, session_id="seed", owner_id="alice",
    )
    assert len(seed["memory_candidate_ids"]) == 1
    agent_loop.run("我喜欢什么茶？", verbose=False, session_id="before", owner_id="alice")
    assert "茉莉花茶" not in prompts[-1]
    item = memory_store.review("alice", seed["memory_candidate_ids"][0], approve=True)
    assert [saved.id for saved in memory_store.list_active("alice")] == [item.id]
    agent_loop.run("我喜欢什么茶？", verbose=False, session_id="after", owner_id="alice")
    assert "我喜欢茉莉花茶" in prompts[-1]
    assert memory_store.delete("alice", item.id)
    agent_loop.run("我喜欢什么茶？", verbose=False, session_id="deleted", owner_id="alice")
    assert "茉莉花茶" not in prompts[-1]


def test_duplicate_pending_and_rejection(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    item = memory_writer.extract(
        owner_id="alice", session_id="s", run_id="r", user_text="以后请用中文回答",
        stopped_by="done",
    )[0]
    first = memory_store.propose(item)
    assert memory_store.propose(item) == first
    assert memory_store.review("alice", first, approve=False) is None
    assert memory_store.search("alice", "中文") == []


def test_reviewed_preference_revision_supersedes_old_value(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    base = dict(owner_id="alice", session_id="s", run_id="r", stopped_by="done")
    first = memory_writer.extract(user_text="以后请用中文回答", **base)[0]
    second = memory_writer.extract(user_text="以后请用英文回答", **base)[0]
    assert first.key == second.key
    old = memory_store.review("alice", memory_store.propose(first), approve=True)
    new = memory_store.review("alice", memory_store.propose(second), approve=True)
    assert old.id != new.id
    assert [item.id for item in memory_store.search("alice", "回答", scope="user")] == [new.id]


def test_review_api_uses_authenticated_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    item = memory_writer.extract(
        owner_id="alice", session_id="s", run_id="r", user_text="以后请用中文回答",
        stopped_by="done",
    )[0]
    candidate_id = memory_store.propose(item)
    current_user = {"username": "bob"}
    main.app.dependency_overrides[main.require_memory_user] = lambda: current_user
    try:
        client = TestClient(main.app)
        assert client.get("/memories/candidates").json() == {"candidates": []}
        blocked = client.post(
            f"/memories/candidates/{candidate_id}/review", json={"approve": True},
        )
        assert blocked.status_code == 404
        current_user["username"] = "alice"
        listed = client.get("/memories/candidates")
        assert listed.status_code == 200
        assert listed.json()["candidates"][0]["item"]["metadata"]["source_text"] == item.content
        reviewed = client.post(
            f"/memories/candidates/{candidate_id}/review", json={"approve": True},
        )
        assert reviewed.status_code == 200
        assert reviewed.json()["memory"]["content"] == item.content
        assert client.get("/memories/candidates").json() == {"candidates": []}
        memory_id = reviewed.json()["memory"]["id"]
        assert [row["id"] for row in client.get("/memories").json()["memories"]] == [memory_id]
        current_user["username"] = "bob"
        assert client.get("/memories").json() == {"memories": []}
        assert client.delete(f"/memories/{memory_id}").status_code == 404
        current_user["username"] = "alice"
        assert client.delete(f"/memories/{memory_id}").json() == {"deleted": True}
        assert client.get("/memories").json() == {"memories": []}
    finally:
        main.app.dependency_overrides.pop(main.require_memory_user, None)


def test_memory_api_requires_real_login_even_in_debug_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    monkeypatch.setattr(config, "AUTH_REQUIRED", False)
    client = TestClient(main.app)
    assert client.get("/memories/candidates").status_code == 401
