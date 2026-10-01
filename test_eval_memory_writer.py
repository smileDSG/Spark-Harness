"""Evaluation isolation and frozen data guards."""

import json

import eval_memory_writer
import memory_store
import memory_writer


def test_frozen_dataset_rejects_mutation(tmp_path):
    samples = eval_memory_writer.load_samples()
    assert len(samples) == 6
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps({"samples": samples[:-1]}, ensure_ascii=False), encoding="utf-8")
    try:
        eval_memory_writer.load_samples(changed)
    except ValueError:
        pass
    else:
        raise AssertionError("changed scenario data must fail before any model call")


def test_runner_passes_only_statement_and_question_to_agent(tmp_path, monkeypatch):
    samples = eval_memory_writer.load_samples()
    allowed = {text for sample in samples for text in (sample["statement"], sample["question"])}
    calls = []

    def fake_run(text, *, owner_id, session_id, **kwargs):
        assert text in allowed
        assert session_id in ("seed", "baseline", "treatment")
        calls.append((text, owner_id, session_id))
        candidate_ids = []
        if session_id == "seed":
            item = memory_writer.extract(
                owner_id=owner_id, session_id=session_id, run_id="test-run",
                user_text=text, stopped_by="done",
            )[0]
            candidate_ids = [memory_store.propose(item)]
        visible = memory_store.search(owner_id, text, scope="user")
        memory_messages = [{"role": "user", "content": item.content} for item in visible]
        return {
            "answer": "测试回答", "tokens": 1, "seconds": 0.01,
            "stopped_by": "done", "memory_candidate_ids": candidate_ids,
            "context_packs": [{"total_estimated_tokens": 100, "sections": [
                {"name": "memory", "messages": memory_messages},
            ]}],
        }

    monkeypatch.setattr(eval_memory_writer.agent_loop, "run", fake_run)
    rows = eval_memory_writer.run(output=tmp_path / "results.jsonl")
    assert len(rows) == 6
    assert all(not row["error"] for row in rows)
    assert len(calls) == 18
    assert all(not row["baseline"]["injected_memory"] for row in rows)
    assert all(row["candidate_sources"] == [sample["statement"]]
               for row, sample in zip(rows, samples))
