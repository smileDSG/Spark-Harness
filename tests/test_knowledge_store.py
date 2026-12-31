from pathlib import Path
import uuid

import knowledge_store


def test_knowledge_is_owner_scoped_searchable_and_editable():
    original_db = knowledge_store.DB_FILE
    test_db = Path(__file__).with_name(f".knowledge-test-{uuid.uuid4().hex}.db")
    knowledge_store.DB_FILE = test_db
    try:
        item = knowledge_store.create("alice", {
            "title": "本地缓存策略",
            "summary": "图片缓存按内容哈希命名。",
            "content": "## 结论\n用内容哈希作为缓存键。",
            "category": "decision",
            "project": "移动端",
            "source_session_id": "session-a",
        })

        result = knowledge_store.list_items("alice", query="哈希", category="decision")
        assert [entry["id"] for entry in result["items"]] == [item["id"]]
        assert result["projects"] == ["移动端"]
        assert knowledge_store.list_items("bob")["items"] == []

        updated = knowledge_store.update("alice", item["id"], {
            "title": "调整后的缓存策略",
            "summary": "保持按内容哈希命名。",
            "content": "改为按内容哈希作为缓存键。",
            "category": "solution",
            "project": "移动端",
        })
        assert updated["title"] == "调整后的缓存策略"
        assert updated["source_session_id"] == "session-a"
        assert knowledge_store.delete("alice", item["id"])
        assert not knowledge_store.delete("bob", item["id"])
    finally:
        knowledge_store.DB_FILE = original_db
        test_db.unlink(missing_ok=True)
