"""真实模型摘要器评测（Phase 98）—— 字面事实保留 + 质量门行为。

验证三件事（对照确定性摘要基线）：
  1. 模型摘要的字面事实保留率：必保留事实（文件名/日期/数字/决定）在摘要正文里
     是否逐字幸存——这是 2026-10-04 v2 复跑发现"汇总意译洗掉字面词"的直接量化；
  2. 质量门（summary_quality）对模型摘要的接受率与回退原因；
  3. 增量合并：第二轮摘要在游标推进后，能否保留第一轮的事实。

诚实边界：
  - 只做字面事实匹配 + 结构质量门，不做语义/可读性评分；
  - 小样本（每臂 6 条场景），不宣称生产阈值（threshold_calibration=not_claimed 口径）；
  - 延迟与 token 只做观察记录，不设门槛。

用法：先起模型服务，再
  python eval_summary_model.py            # 两臂都跑
  python eval_summary_model.py --arm deterministic
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from context_summary import RollingSummaryBuilder
from summary_generator import DeterministicSummaryGenerator, ModelSummaryGenerator
from summary_quality import evaluate_summary

# 每条场景：多轮对话（偶数 user / 奇数 assistant 交替），事实内嵌在 user 消息里。
SCENARIOS = [
    {
        "id": "files_and_dates",
        "required": ["计划.md", "2026-09-30", "4000"],
        "forbidden": [],
        "turns": [
            "我们把评审定在 2026-09-30，材料都放进 计划.md。",
            "好的，已记录评审时间和文件。",
            "token 预算调到 4000，超了就先收口。",
            "明白，预算按 4000 执行。",
            "另外把验收标准写成三行，别合并。",
            "收到，验收标准保持三行。",
        ],
    },
    {
        "id": "numbers_and_owner",
        "required": ["并发 8", "QUEUE-EXP-2026", "59.77"],
        "forbidden": [],
        "turns": [
            "排队实验的结论：并发 8 的时候队尾等了 59.77 秒。",
            "已记录排队实验数据。",
            "实验用的邀请码是 QUEUE-EXP-2026，别删。",
            "好的，邀请码保留。",
            "下次压测前先把这个数据放进报告。",
            "明白。",
        ],
    },
    {
        "id": "decision_and_undo",
        "required": ["SQLite", "不迁移 Postgres", "REST"],
        "forbidden": [],
        "turns": [
            "存储继续用 SQLite，不迁移 Postgres。",
            "已确认存储选型。",
            "对外接口保持 REST，不引入 GraphQL。",
            "记录了接口决定。",
            "这个周末天气不错，我们聊点别的吧。",
            "哈哈好啊。",
        ],
    },
    {
        "id": "incremental_two_waves",
        "required": ["评审 2026-09-30", "目录改成 docs2"],
        "forbidden": [],
        "turns": [
            "第一波约定：评审 2026-09-30。",
            "好的。",
            "文件都在 计划.md 里。",
            "明白。",
            "顺便说一句今天咖啡不错。",
            "是吧。",
        ],
        "second_wave": [
            "第二波约定：目录改成 docs2。",
            "已确认。",
            "评审时间不变。",
            "好的。",
        ],
    },
    {
        "id": "noise_control",
        "required": ["预算 4000", "三行验收"],
        "forbidden": ["今天天气", "咖啡"],
        "turns": [
            "记住：预算 4000。",
            "好的。",
            "今天天气真好啊。",
            "是啊。",
            "验收要写成三行验收。",
            "记下了。",
            "中午吃咖啡配面包。",
            "不错。",
        ],
    },
    {
        "id": "paths_and_ids",
        "required": ["rag/store.py", "op-c93fd731", "attempt 3"],
        "forbidden": [],
        "turns": [
            "这个 bug 的位置在 rag/store.py 的 upsert 分支。",
            "已记录位置。",
            "涉及的 operation_id 是 op-c93fd731，已经是 attempt 3。",
            "记下了。",
            "修完补一条回归。",
            "明白。",
        ],
    },
]

BUILDER = RollingSummaryBuilder(recent_messages=2, max_summary_tokens=320)


def build_history(turns):
    history = []
    for i, content in enumerate(turns, start=1):
        history.append({
            "message_id": i,
            "role": "user" if i % 2 else "assistant",
            "content": content,
        })
    return history


def evaluate_arm(name, generator, scenario, previous=None, history=None):
    history = history if history is not None else build_history(scenario["turns"])
    t0 = time.monotonic()
    candidate = generator.generate(history, previous=previous)
    latency = round(time.monotonic() - t0, 3)
    report = evaluate_summary(
        candidate,
        previous=previous,
        max_tokens=BUILDER.max_summary_tokens,
        required_facts=scenario["required"],
        forbidden_facts=scenario["forbidden"],
    )
    data = report.to_dict()
    text = str((candidate.to_dict() if hasattr(candidate, "to_dict") else candidate or {}).get("text") or "")
    retained = [f for f in scenario["required"] if f in text]
    noise = [f for f in scenario["forbidden"] if f in text]
    return {
        "scenario": scenario["id"],
        "arm": name,
        "wave": 2 if name.endswith("_wave2") else 1,
        "produced": candidate is not None,
        "gate_accepted": data.get("accepted"),
        "reason_codes": data.get("reason_codes"),
        "source": (candidate.to_dict() if hasattr(candidate, "to_dict") else candidate or {}).get("source"),
        "fact_retention": f"{len(retained)}/{len(scenario['required'])}",
        "missing_facts": [f for f in scenario["required"] if f not in retained],
        "noise_hits": noise,
        "token_count": data.get("token_count"),
        "latency_seconds": latency,
        "text": text[:400],
    }


def run(arm: str, model_url: str | None) -> list[dict]:
    rows = []
    for scenario in SCENARIOS:
        if arm == "deterministic":
            generator = DeterministicSummaryGenerator(BUILDER)
        else:
            from summary_generator import ModelSummaryGenerator  # 真实模型走 model_client
            generator = ModelSummaryGenerator(BUILDER)
        rows.append(evaluate_arm(arm, generator, scenario))
        # 增量场景补第二轮
        if scenario.get("second_wave"):
            first = generator.generate(build_history(scenario["turns"]))
            extended = build_history(scenario["turns"] + scenario["second_wave"])
            rows.append(evaluate_arm(arm + "_wave2", generator, scenario,
                                     previous=first, history=extended))
            # wave2 行单独打标，聚合时按 wave 分桶
    return rows


def summarize(rows: list[dict]) -> dict:
    base = [r for r in rows if r.get("wave") == 1]
    inc = [r for r in rows if r.get("wave") == 2]
    def agg(items):
        total = sum(int(r["fact_retention"].split("/")[1]) for r in items)
        kept = sum(int(r["fact_retention"].split("/")[0]) for r in items)
        return {
            "fact_retention": f"{kept}/{total}",
            "gate_accepted": sum(1 for r in items if r["gate_accepted"]),
            "cases": len(items),
            "noise_hits": sum(len(r["noise_hits"]) for r in items),
            "avg_tokens": round(sum(r["token_count"] or 0 for r in items) / max(1, len(items)), 1),
            "max_latency_seconds": max((r["latency_seconds"] for r in items), default=0),
        }
    return {"first_wave": agg(base), "incremental": agg(inc)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="真实模型摘要器评测（字面事实保留 + 质量门）")
    parser.add_argument("--arm", choices=("deterministic", "model", "both"), default="both")
    parser.add_argument("--output")
    args = parser.parse_args(argv)

    arms = ["deterministic", "model"] if args.arm == "both" else [args.arm]
    rows = []
    for arm in arms:
        print(f"[run] arm={arm} …")
        rows.extend(run(arm, None))

    report = {
        "version": "summary_model_eval_v1",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "threshold_calibration": "not_claimed",
        "model": None,
        "rows": rows,
        "summary": {arm: summarize([r for r in rows if r["arm"].startswith(arm)]) for arm in arms},
    }
    out = Path(args.output) if args.output else (
        Path(__file__).resolve().parent.parent / "data/eval_reports" /
        f"summary_model_eval_{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for arm in arms:
        print(f"[{arm}]", json.dumps(report["summary"][arm], ensure_ascii=False))
    print("[output]", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
