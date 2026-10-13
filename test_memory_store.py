"""长期 Memory 契约、范围隔离、覆盖、过期和撤销测试。"""

from pathlib import Path
from tempfile import TemporaryDirectory

import memory_store
from contracts import MemoryItem


def _item(**changes):
    data = {
        "owner_id": "alice",
        "scope": "user",
        "kind": "semantic",
        "key": "preferred_language",
        "content": "用户偏好中文回答",
        "source_type": "user_confirmed",
        "confidence": 1.0,
        "importance": 0.8,
        "tags": ["preference", "language"],
    }
    data.update(changes)
    return MemoryItem(**data)


def test_memory_save_search_isolated_and_ranked():
    old_db = memory_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        memory_store.DB_FILE = Path(temp_dir) / "memory.db"
        try:
            preferred = memory_store.save(_item())
            memory_store.save(_item(
                owner_id="bob", content="用户偏好英文回答", importance=1.0,
            ))
            memory_store.save(_item(
                key="editor", content="项目使用 VS Code", kind="entity", importance=0.6,
            ))
            results = memory_store.search("alice", "中文回答")
        finally:
            memory_store.DB_FILE = old_db
    assert results[0].id == preferred.id
    assert all(item.owner_id == "alice" for item in results)
    assert all("英文" not in item.content for item in results)


def test_memory_same_key_supersedes_old_and_delete_hides_item():
    old_db = memory_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        memory_store.DB_FILE = Path(temp_dir) / "memory.db"
        try:
            old = memory_store.save(_item(content="回答要简洁"))
            new = memory_store.save(_item(content="回答要详细"))
            results = memory_store.search("alice", "回答")
            deleted = memory_store.delete("alice", new.id)
            after_delete = memory_store.search("alice", "回答")
        finally:
            memory_store.DB_FILE = old_db
    assert old.id != new.id
    assert [item.id for item in results] == [new.id]
    assert deleted is True
    assert after_delete == []


def test_memory_expired_and_empty_query_behavior():
    old_db = memory_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        memory_store.DB_FILE = Path(temp_dir) / "memory.db"
        try:
            memory_store.save(_item(
                key="expired", content="临时事实", expires_at="2000-01-01T00:00:00",
            ))
            memory_store.save(_item(
                key="active", content="稳定事实", importance=0.9,
            ))
            results = memory_store.search("alice", "")
        finally:
            memory_store.DB_FILE = old_db
    assert [item.key for item in results] == ["active"]


def test_memory_requires_scope_id_and_confirmation_for_derived_content():
    old_db = memory_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        memory_store.DB_FILE = Path(temp_dir) / "memory.db"
        try:
            try:
                memory_store.save(_item(scope="project", content="缺 scope_id"))
            except memory_store.MemoryError:
                pass
            else:
                raise AssertionError("project Memory 必须要求 scope_id")
            derived = _item(
                key="tool_fact", content="工具推导事实", source_type="tool",
                scope="project", scope_id="project-a",
            )
            try:
                memory_store.save(derived)
            except memory_store.MemoryError:
                pass
            else:
                raise AssertionError("未经确认的工具事实不能直接写入")
            candidate_id = memory_store.propose(derived)
            assert memory_store.search(
                "alice", "工具推导", scope="project", scope_id="project-a"
            ) == []
            try:
                memory_store.review("bob", candidate_id, approve=True)
            except memory_store.MemoryError:
                pass
            else:
                raise AssertionError("其他 owner 不得审核候选")
            stored = memory_store.review("alice", candidate_id, approve=True)
            assert stored.source_type == "user_confirmed"
            assert stored.source_ref == derived.source_ref
            assert stored.metadata["review_candidate_id"] == candidate_id
            assert memory_store.search(
                "alice", "工具推导", scope="project", scope_id="project-a"
            )[0].id == stored.id
            try:
                memory_store.review("alice", candidate_id, approve=True)
            except memory_store.MemoryError:
                pass
            else:
                raise AssertionError("候选只能审核一次")
        finally:
            memory_store.DB_FILE = old_db


def test_rejected_candidate_and_cross_owner_id_cannot_change_active_memory():
    old_db = memory_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        memory_store.DB_FILE = Path(temp_dir) / "memory.db"
        try:
            original = memory_store.save(_item(id="shared-id"))
            rejected = memory_store.propose(_item(
                key="new_fact", content="不可信内容", source_type="agent_derived",
            ))
            assert memory_store.review("alice", rejected, approve=False) is None
            assert memory_store.search("alice", "不可信") == []
            try:
                memory_store.save(_item(
                    id="shared-id", owner_id="bob", content="覆盖 Alice 的记忆",
                ))
            except memory_store.MemoryError:
                pass
            else:
                raise AssertionError("不能通过共享 id 改写其他 owner 的记忆")
            assert memory_store.search("alice", "中文")[0].id == original.id
            assert memory_store.search("bob", "覆盖") == []
        finally:
            memory_store.DB_FILE = old_db


def test_memory_search_requires_exact_session_scope():
    old_db = memory_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        memory_store.DB_FILE = Path(temp_dir) / "memory.db"
        try:
            user_item = memory_store.save(_item())
            first_session = memory_store.save(_item(
                scope="session", scope_id="session-a", key="task_file",
                kind="episodic", content="当前任务文件是 alpha.md",
            ))
            memory_store.save(_item(
                scope="session", scope_id="session-b", key="task_file",
                kind="episodic", content="另一个任务文件是 beta.md",
            ))
            user_results = memory_store.search("alice", "文件", scope="user")
            session_results = memory_store.search(
                "alice", "文件", scope="session", scope_id="session-a",
            )
        finally:
            memory_store.DB_FILE = old_db
    assert [item.id for item in user_results] == [user_item.id]
    assert [item.id for item in session_results] == [first_session.id]


def test_memory_search_ignores_common_question_words(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    memory_store.save(_item(key="favorite_tea", content="我喜欢茉莉花茶"))
    assert memory_store.search("alice", "我的手机型号是什么？") == []
    assert memory_store.search("alice", "我喜欢什么茶？")
    assert memory_store.search("alice", "我的") == []
    assert memory_store.search("alice", "")


def test_memory_search_bm25_prefers_rare_term(tmp_path, monkeypatch):
    """共享 BM25：稀有词命中应压过高频词命中——朴素命中计数(naive)做不到这点。

    语料里 "tea" 出现在 3 条高 importance 记忆、"peanut" 只在 1 条低 importance 记忆。
    查询 "tea peanut" 下，naive 计数二者都命中 1 词 → 靠 importance 会把 tea 条排前；
    BM25 给稀有词 peanut 高 IDF → 即便 importance 更低，含 peanut 的条也排第一。
    """
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    common = []
    for i, key in enumerate(("t1", "t2", "t3")):
        common.append(memory_store.save(_item(
            key=key, content=f"user likes tea variant {i}", importance=0.9,
        )))
    rare = memory_store.save(_item(
        key="allergy", content="peanut allergy warning", importance=0.2,
    ))
    results = memory_store.search("alice", "tea peanut", limit=5)
    ids = [item.id for item in results]
    # 稀有词命中排第一（证明用了 IDF 加权，而非朴素命中数）
    assert ids[0] == rare.id
    # 高频词命中仍在结果里，只是被排在后面
    assert any(item.id in {c.id for c in common} for item in results[1:])


def test_memory_search_ties_do_not_depend_on_insert_order(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "_now", lambda: "2026-09-27T00:00:00")
    orders = []
    for index, keys in enumerate((("alpha", "beta"), ("beta", "alpha"))):
        monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / f"tie-{index}.db")
        for key in keys:
            memory_store.save(_item(key=key, content="same searchable fact"))
        orders.append([item.key for item in memory_store.search("alice", "searchable")])
    assert orders == [["beta", "alpha"], ["beta", "alpha"]]


def test_approved_candidate_atomically_supersedes_same_key():
    old_db = memory_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        memory_store.DB_FILE = Path(temp_dir) / "memory.db"
        try:
            old = memory_store.save(_item(content="回答要简洁"))
            candidate_id = memory_store.propose(_item(
                content="回答需要详细解释", source_type="reflection",
            ))
            current = memory_store.review("alice", candidate_id, approve=True)
            visible = memory_store.search("alice", "回答")
        finally:
            memory_store.DB_FILE = old_db
    assert current is not None
    assert current.id != old.id
    assert [item.id for item in visible] == [current.id]


def test_agent_memory_recall_is_owner_and_session_scoped(monkeypatch):
    import agent_loop

    calls = []
    user_memory = _item(key="response_style", content="默认简洁回答")
    session_memory = _item(
        key="response_style", scope="session", scope_id="session-a",
        content="本会话需要详细回答",
    )

    def fake_search(owner_id, query, **kwargs):
        calls.append((owner_id, query, kwargs))
        if kwargs.get("scope") == "user":
            return [user_memory]
        return [session_memory]

    monkeypatch.setattr(agent_loop.memory_store, "search", fake_search)
    assert agent_loop._recall_memories("", "session-a", "需要查的目标") == []
    assert calls == []
    recalled = agent_loop._recall_memories("alice", "session-a", "需要查的目标")
    assert calls == [
        ("alice", "需要查的目标", {"scope": "user", "limit": 8}),
        ("alice", "需要查的目标", {
            "scope": "session", "scope_id": "session-a", "limit": 8,
        }),
    ]
    assert recalled == [session_memory]


if __name__ == "__main__":
    test_memory_save_search_isolated_and_ranked()
    test_memory_same_key_supersedes_old_and_delete_hides_item()
    test_memory_expired_and_empty_query_behavior()
    print("3 passed")
