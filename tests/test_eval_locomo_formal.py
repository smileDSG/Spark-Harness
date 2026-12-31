"""Deterministic manifest, run order, and final-request audit checks."""

from collections import Counter
import json

import eval_locomo_formal as formal
import pytest


def _samples():
    samples = []
    for sample_id in formal.HOLDOUT_IDS:
        qa = []
        for category in range(1, 6):
            for index in range(4):
                qa.append({
                    "category": category,
                    "question": f"Question {category}-{index}?",
                    "answer": None if category == 5 else "Known",
                    "evidence": ["D1:1", "D2:1"] if index % 2 else ["D1:1"],
                })
        samples.append({
            "sample_id": sample_id,
            "conversation": {
                "speaker_a": "A", "speaker_b": "B",
                "session_1": [{"dia_id": "D1:1", "speaker": "A", "text": "Earlier."}],
                "session_1_date_time": "1 May 2023",
                "session_2": [{"dia_id": "D2:1", "speaker": "B", "text": "Later."}],
                "session_2_date_time": "2 May 2023",
            },
            "qa": qa,
        })
    return samples


def test_manifest_is_deterministic_balanced_and_has_no_answers():
    samples = _samples()
    first = formal.build_manifest(samples, "a" * 64)
    second = formal.build_manifest(list(reversed(samples)), "a" * 64)
    assert first == second
    assert len(first["items"]) == 100
    assert Counter(item["category"] for item in first["items"]) == {
        category: 20 for category in range(1, 6)
    }
    assert all("answer" not in item and "evidence" not in item
               for item in first["items"])
    for category in range(1, 6):
        counts = Counter(item["sample_id"] for item in first["items"]
                         if item["category"] == category)
        assert set(counts.values()) == {2, 3}


def test_run_order_repeats_each_pair_three_times():
    manifest = formal.build_manifest(_samples(), "b" * 64)
    runs = formal.planned_runs(manifest)
    assert len(runs) == 1200
    assert runs == formal.planned_runs(manifest)
    counts = Counter((run["manifest_id"], run["condition"]) for run in runs)
    assert set(counts.values()) == {3}


def test_final_request_audit_uses_sent_messages(monkeypatch):
    captured = []
    monkeypatch.setattr(formal.model_client, "_post", lambda body: captured.append(body))
    with formal.capture_requests() as requests:
        formal.model_client._post({
            "model": "test", "messages": [
                {"role": "user", "content": "Evidence [D1:1]"},
            ],
        })
    assert len(requests) == 1
    row = {"evidence_ids": ["D1:1"], "retrieved_evidence_ids": ["D1:1"]}
    audit = formal.audit_final_request(requests, row)
    assert audit["gold_ids_in_final_request"] == ["D1:1"]
    assert audit["retrieved_ids_in_final_request"] == ["D1:1"]
    assert audit["within_budget"] is True


def test_audit_rejects_oversized_earlier_request(monkeypatch):
    monkeypatch.setattr(formal.config, "PROMPT_CONTEXT_TOKENS", 1000)
    requests = [
        {"messages": [{"role": "user", "content": "x" * 5000}]},
        {"messages": [{"role": "user", "content": "Evidence [D1:1]"}]},
    ]
    row = {"evidence_ids": ["D1:1"], "retrieved_evidence_ids": ["D1:1"]}
    audit = formal.audit_final_request(requests, row)
    assert audit["request_count"] == 2
    assert audit["request_audit"][0]["within_budget"] is False
    assert audit["request_audit"][1]["within_budget"] is False  # output reserve
    assert audit["within_budget"] is False


def test_full_holdout_stub_preserves_failures_and_all_runs(tmp_path, monkeypatch):
    dataset = tmp_path / "locomo.json"
    dataset.write_text("[]", encoding="utf-8")
    samples = _samples()
    frozen_sha = "a" * 64
    manifest = formal.build_manifest(samples, frozen_sha)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    output = tmp_path / "raw.jsonl"
    config_output = tmp_path / "config.json"
    original_hash = formal.file_sha256
    monkeypatch.setattr(formal, "DATA_SHA256", frozen_sha)
    monkeypatch.setattr(formal, "file_sha256", lambda path: (
        frozen_sha if path == dataset else original_hash(path)))
    monkeypatch.setattr(formal, "load_samples", lambda path: samples)
    monkeypatch.setattr(formal, "seed_lexical_corpus", lambda sample, path: 0)
    monkeypatch.setattr(formal.model_client, "_post", lambda body: {})
    calls = 0

    def fake_run_case(sample, question_index, qa, condition, run_dir, corpus):
        nonlocal calls
        calls += 1
        formal.model_client._post({
            "messages": [{"role": "user", "content": "Evidence [D1:1]"}],
        })
        if calls == 2:
            raise RuntimeError("synthetic failure")
        return {"evidence_ids": qa["evidence"],
                "retrieved_evidence_ids": qa["evidence"]}

    monkeypatch.setattr(formal, "run_case", fake_run_case)
    formal.run_holdout(dataset, manifest_path, output, config_output, "b" * 64)
    rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1200
    assert sum("error" in row for row in rows) == 1
    assert rows[1]["request_count"] == 1
    assert len(rows[1]["request_audit"][0]["sha256"]) == 64
    assert all(row["request_audit"][0]["within_budget"] for row in rows if "error" not in row)
    assert Counter((row["manifest_id"], row["condition"]) for row in rows) == {
        pair: 3 for pair in {(row["manifest_id"], row["condition"]) for row in rows}
    }
    assert json.loads(config_output.read_text(encoding="utf-8"))["model_sha256"] == "b" * 64

    output.write_text("\n".join(json.dumps(row) for row in rows[:50]) + "\n",
                      encoding="utf-8")
    formal.run_holdout(dataset, manifest_path, output, config_output, "b" * 64,
                       resume=True)
    resumed = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert len(resumed) == 1200
    assert resumed[:50] == rows[:50]
    assert calls == 2350

    with pytest.raises(ValueError, match="resume config differs"):
        formal.run_holdout(dataset, manifest_path, output, config_output, "c" * 64,
                           resume=True)
    resumed[0]["condition"] = "baseline" if resumed[0]["condition"] != "baseline" else "oracle_evidence"
    output.write_text("\n".join(json.dumps(row) for row in resumed) + "\n",
                      encoding="utf-8")
    with pytest.raises(ValueError, match="diverges from plan"):
        formal.run_holdout(dataset, manifest_path, output, config_output, "b" * 64,
                           resume=True)
