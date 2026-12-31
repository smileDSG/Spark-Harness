"""复杂 ContextPolicy 合成评测的确定性回归。"""

from eval_context_policy_complex import STRATEGIES, build_case, load_scenarios, evaluate_case, summarize


def run_all():
    cases = [build_case(item) for item in load_scenarios()]
    rows = [evaluate_case(case, strategy) for case in cases for strategy in STRATEGIES]
    assert len(rows) == 30
    summary = summarize(rows)
    assert summary["legacy"]["cases"] == 5
    assert summary["legacy"]["overflow_rate"] == 1.0
    assert summary["char_trim"]["overflow_rate"] == 0
    assert summary["prompt_pack"]["overflow_rate"] == 0
    for strategy in ("prompt_pack", "3k", "4k", "6k"):
        assert summary[strategy]["overflow_rate"] == 0
    assert any(row["compression_actions"] for row in rows)
    assert any(row["control_events"] for row in rows)
    print("complex context policy evaluation tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_all())
