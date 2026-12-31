"""摘要质量门的确定性评测入口。

评测结构质量，不评估模型摘要的自然语言流畅度。每条样本明确给出旧摘要、
候选摘要、必保留/禁保留事实和期望决策，避免把一次生成成功当成质量证明。
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from summary_quality import evaluate_summary


ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = ROOT / "data" / "eval_scenarios" / "summary_quality_v1.json"
REPORT = ROOT / "data" / "eval_reports" / "summary_quality_v1.json"


def load_cases(path: Path = SCENARIOS) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def evaluate_case(case: dict[str, Any]) -> dict[str, Any]:
    report = evaluate_summary(
        case.get("candidate"),
        previous=case.get("previous"),
        max_tokens=int(case.get("max_tokens", 320)),
        required_facts=case.get("required_facts", []),
        forbidden_facts=case.get("forbidden_facts", []),
    )
    expected = bool(case["expected_accept"])
    data = report.to_dict()
    data.update({
        "case_id": case["id"],
        "expected_accept": expected,
        "correct": report.accepted == expected,
    })
    return data


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rejected = [row for row in rows if not row["expected_accept"]]
    false_accepts = [row for row in rejected if row["accepted"]]
    return {
        "cases": len(rows),
        "gate_accuracy": round(
            sum(bool(row["correct"]) for row in rows) / len(rows), 3
        ) if rows else 0.0,
        "rollback_recall": round(
            sum(not row["accepted"] for row in rejected) / len(rejected), 3
        ) if rejected else 1.0,
        "false_accept_rate": round(len(false_accepts) / len(rejected), 3) if rejected else 0.0,
        "reason_coverage": round(
            sum(bool(row["reason_codes"]) == (not row["accepted"]) for row in rows) / len(rows), 3
        ) if rows else 0.0,
        "avg_token_count": round(
            sum(int(row["token_count"]) for row in rows) / len(rows), 1
        ) if rows else 0.0,
    }


def run(path: Path = SCENARIOS, report_path: Path = REPORT) -> dict[str, Any]:
    rows = [evaluate_case(case) for case in load_cases(path)]
    result = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "scenario_file": str(path),
        "summary": summarize(rows),
        "rows": rows,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", type=Path, default=SCENARIOS)
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args()
    result = run(args.scenario, args.report)
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    return 0 if result["summary"]["gate_accuracy"] == 1.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

