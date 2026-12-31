"""Focused checks for the LoCoMo adapter; no model service required."""

import agent_loop
import memory_store
from eval_locomo import (
    conversation_turns, run_case, score_answer, seed_lexical_corpus, selected_questions,
    selected_unanswerable,
)


def test_turns_keep_session_timestamp_and_evidence_ids():
    sample = {
        "conversation": {
            "speaker_a": "A", "speaker_b": "B",
            "session_2": [{"dia_id": "D2:1", "speaker": "A", "text": "later"}],
            "session_2_date_time": "2 June 2024",
            "session_1": [{"dia_id": "D1:1", "speaker": "B", "text": "yesterday"}],
            "session_1_date_time": "1 June 2024",
        },
        "qa": [
            {"question": "When?", "answer": "31 May 2024", "evidence": ["D1:1"]},
            {"question": "Unknown?", "evidence": ["D2:1"], "category": 5},
            {"question": "Broken?", "answer": "x", "evidence": ["D3:1"]},
        ],
    }
    turns = conversation_turns(sample)
    assert [turn["dia_id"] for turn in turns] == ["D1:1", "D2:1"]
    assert turns[0]["session_date"] == "1 June 2024"
    assert [index for index, _ in selected_questions(sample, 10)] == [0]
    assert [index for index, _ in selected_unanswerable(sample, 10)] == [1]


def test_surface_score_is_only_lexical():
    assert score_answer("The adoption agencies.", "Adoption agencies") == {
        "exact_match": 1, "token_f1": 1.0,
    }
    assert score_answer("领养机构", "Adoption agencies")["token_f1"] == 0.0


def test_lexical_corpus_needs_no_qa_and_preserves_source(tmp_path, monkeypatch):
    sample = {
        "sample_id": "conv-test",
        "conversation": {
            "speaker_a": "A", "speaker_b": "B",
            "session_1": [{
                "dia_id": "D1:1", "speaker": "A",
                "text": "I researched adoption agencies.",
            }],
            "session_1_date_time": "8 May 2023",
        },
    }
    database = tmp_path / "lexical.db"
    monkeypatch.setattr(memory_store, "DB_FILE", database)
    assert seed_lexical_corpus(sample, database) == 1
    found = memory_store.search(
        "locomo-eval-conv-test", "What adoption agencies?", scope="user", limit=8,
    )
    assert [item.metadata["dia_id"] for item in found] == ["D1:1"]
    assert found[0].source_ref == "D1:1"
    assert found[0].metadata["review_candidate_id"].startswith("candidate-")


def test_v2_runs_through_agent_memory_recall(tmp_path, monkeypatch):
    sample = {
        "sample_id": "conv-test",
        "conversation": {
            "speaker_a": "A", "speaker_b": "B",
            "session_1": [
                {"dia_id": "D1:1", "speaker": "A", "text": "I opened a store."},
                {"dia_id": "D1:2", "speaker": "B", "text": "I launched an ad campaign."},
            ],
            "session_1_date_time": "8 May 2023",
        },
    }
    qa = {
        "question": "Who launched an ad campaign?", "answer": "B",
        "evidence": ["D1:2"], "category": 1,
    }
    database = tmp_path / "corpus.db"
    monkeypatch.setattr(memory_store, "DB_FILE", database)
    seed_lexical_corpus(sample, database)
    real_search = memory_store.search

    def fake_run(question, **kwargs):
        found = memory_store.search(kwargs["owner_id"], question,
                                    scope="user", limit=8)
        assert [item.metadata["dia_id"] for item in found][0] == "D1:2"
        return {
            "answer": "B", "tokens": 10, "stopped_by": "done", "mode": "direct",
            "context_packs": [{"sections": [{
                "name": "memory", "estimated_tokens": 10,
                "messages": [{"content": "[D1:2] B: I launched an ad campaign."}],
            }], "compression_actions": []}],
        }

    monkeypatch.setattr(agent_loop, "run", fake_run)
    result = run_case(sample, 0, qa, "retrieval_v2", tmp_path, database)
    assert result["injected_evidence_ids"] == ["D1:2"]
    assert memory_store.search is real_search


def test_temporal_prompt_keeps_oracle_evidence_and_adds_only_static_instruction(
        tmp_path, monkeypatch):
    sample = {
        "sample_id": "conv-test",
        "conversation": {
            "speaker_a": "A", "speaker_b": "B",
            "session_1": [{"dia_id": "D1:1", "speaker": "A",
                           "text": "I donated yesterday."}],
            "session_1_date_time": "8 May 2023",
        },
    }
    qa = {"question": "When did A donate?", "answer": "7 May 2023",
          "evidence": ["D1:1"], "category": 2}
    received = []

    def fake_run(question, **kwargs):
        received.append(question)
        assert "7 May 2023" not in question
        return {"answer": "7 May 2023", "tokens": 10, "stopped_by": "done",
                "mode": "direct", "context_packs": [{"sections": [{
                    "name": "memory", "estimated_tokens": 10,
                    "messages": [{"content": "[D1:1] A: I donated yesterday."}],
                }], "compression_actions": []}]}

    monkeypatch.setattr(agent_loop, "run", fake_run)
    candidate = run_case(sample, 0, qa, "oracle_temporal_prompt", tmp_path)
    baseline = run_case(sample, 0, qa, "oracle_evidence", tmp_path)
    assert len(candidate["seeded_memory_ids"]) == len(baseline["seeded_memory_ids"]) == 1
    assert candidate["injected_evidence_ids"] == ["D1:1"]
    assert "session timestamp" in received[0]
    assert "session timestamp" not in received[1]
