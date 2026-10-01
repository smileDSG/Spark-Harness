"""The D diagnostic forms memory from dialogue before any question is read."""

import memory_store
from eval_locomo_d import chronological_candidates, seed_reviewed_memory


def _conversation():
    return {
        "speaker_a": "Alex", "speaker_b": "Blair",
        "session_1_date_time": "2024-01-01",
        "session_1": [
            {"dia_id": "D1:1", "speaker": "Alex", "text": "How have you been?"},
            {"dia_id": "D1:2", "speaker": "Blair", "text": "I started working at the library last month. My password is secret123."},
            {"dia_id": "D1:3", "speaker": "Alex", "text": "I moved to Boston this winter."},
            {"dia_id": "D1:4", "speaker": "Blair", "text": "I enjoy reading historical novels."},
            {"dia_id": "D1:5", "speaker": "Alex", "text": "I joined a local running club."},
        ],
        "session_2_date_time": "2024-02-01",
        "session_2": [
            {"dia_id": "D2:1", "speaker": "Blair", "text": "I became the lead librarian this week."},
        ],
    }


def test_chronological_candidates_are_bounded_and_sourced():
    candidates = chronological_candidates(_conversation())
    assert len([row for row in candidates if row["session"] == "session_1"]) == 3
    assert any(row["dia_id"] == "D2:1" for row in candidates)
    assert all("password" not in row["fact"].lower() for row in candidates)
    assert all(row["fact"] in _conversation()[row["session"]][
        int(row["dia_id"].split(":")[1]) - 1]["text"] for row in candidates)


def test_reviewed_memory_is_owner_private_and_qa_blind(tmp_path, monkeypatch):
    database = tmp_path / "d.db"
    monkeypatch.setattr(memory_store, "DB_FILE", database)
    conversation = _conversation()
    formation = seed_reviewed_memory(conversation, "alice", database)
    assert formation["approved_count"] == 4
    assert memory_store.search("bob", "library", scope="user") == []
    assert memory_store.search("alice", "library", scope="user")
    assert all(item.source_ref in formation["approved_source_ids"]
               for item in memory_store.list_active("alice"))
