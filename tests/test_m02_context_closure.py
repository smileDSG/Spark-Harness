"""M02 第一切片的并发摘要 CAS 与父子预算聚合压力测试。"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

import session_store
from budget import BudgetLedger
from runtime_context import build_run_context


def test_summary_cas_allows_one_writer():
    original_db = session_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        session_store.DB_FILE = Path(temp_dir) / "session.db"
        session_store.init_db()
        session_id = session_store.create_session("cas")
        seed = {
            "text": "v1",
            "version": 1,
            "source": "deterministic",
            "covered_messages": 2,
            "covered_message_id": 2,
        }
        assert session_store.save_summary(session_id, seed)

        workers = 8
        barrier = Barrier(workers)

        def write_candidate(index):
            barrier.wait()
            return session_store.save_summary(
                session_id,
                {
                    **seed,
                    "text": f"candidate-{index}",
                    "version": 2,
                    "covered_messages": 4,
                    "covered_message_id": 4,
                },
                expected_version=1,
            )

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(write_candidate, range(workers)))

        assert sum(bool(result) for result in results) == 1
        saved = session_store.load_summary(session_id)
        assert saved["version"] == 2
        assert saved["covered_message_id"] == 4
        assert saved["text"].startswith("candidate-")
    session_store.DB_FILE = original_db


def test_parent_child_budget_aggregation_preserves_scope():
    parent_ledger = BudgetLedger(token_budget=100)
    parent = build_run_context("父任务", token_budget=100, budget=parent_ledger)
    retrieval = parent.child("retrieval", token_budget=40)
    tools = parent.child("tools", token_budget=40)

    retrieval.record_budget("retrieval", tokens=11)
    retrieval.budget.record_context_estimate(
        {"retrieval": 7}, metadata={"stage": "lookup"}
    )
    tools.record_budget("tool_result", tokens=13)
    tools.budget.record_context_estimate(
        {"tool_result": 9}, metadata={"stage": "react"}
    )

    parent.merge_child_budget(retrieval)
    parent.merge_child_budget(tools)
    snapshot = parent_ledger.snapshot()
    assert parent_ledger.tokens == 24
    assert snapshot["spent_by_bucket"]["retrieval"] == 11
    assert snapshot["spent_by_bucket"]["tool_result"] == 13
    scopes = {
        item.get("metadata", {}).get("scope")
        for item in snapshot["context_estimates"]
    }
    assert scopes == {"retrieval", "tools"}
    assert any(event.get("event") == "child_budget_merged" for event in snapshot["events"])


def run_all():
    test_summary_cas_allows_one_writer()
    test_parent_child_budget_aggregation_preserves_scope()
    print("M02 context closure tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_all())
