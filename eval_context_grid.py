"""Context Precision 网格：top_k × max_chars 在 dev 集上的离线扫描（P0.5 子项）。

用法：
    python eval_context_grid.py                    # 12 格网格 + JSON 明细
    python eval_context_grid.py --cell 8 3000      # 只算一格（校对用）

背景（设计文档 P0.5）：拒答门管"要不要进上下文"，这个网格管"进多少"。
top_k 太大 → 无关块挤进上下文稀释注意力（Context Precision 掉）；
max_chars 太小 → gold 块被预算裁掉（召回掉）。两个旋钮要一起调。

指标口径：
  - Hit@5 / MRR：作用在**实际装进上下文的块**上（picked），不是检索全序列 ——
    模型看不到被预算裁掉的块，被裁掉等于不存在。
  - 上下文精度：|picked ∩ gold| / |picked|，块粒度。
  - 字符精度：gold 块字符数 / 上下文总字符数，更贴近模型真实视角。
  - 平均上下文字符：预算实际用量（装满 = 逼近 max_chars）。

治理口径：本脚本只跑**开发集**。留出集（rag_eval_holdout）只在
"最终选型确认"时跑一次，禁止进调参循环。
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import config
from rag_eval_dataset import RAG_EVAL_SET, validate_dataset
from rag.context import build_context
from rag.ingest import sync
from rag.retriever import search as rag_search
from rag.store import RagStore

TOP_KS = (4, 6, 8, 12)
MAX_CHARS = (1500, 3000, 4500)
DEFAULT_CELL = (8, 3000)


def _cell_metrics(rows: list[dict]) -> dict:
    n = len(rows)
    if not n:
        return {}
    hit5 = sum(r["hit5"] for r in rows) / n
    mrr = sum(r["rr"] for r in rows) / n
    prec = sum(r["ctx_precision"] for r in rows) / n
    char_prec = (sum(r["gold_chars"] for r in rows)
                 / max(1, sum(r["used_chars"] for r in rows)))
    used = sum(r["used_chars"] for r in rows) / n
    return {
        "Hit@5(上下文)": round(hit5, 4),
        "MRR(上下文)": round(mrr, 4),
        "上下文精度": round(prec, 4),
        "字符精度": round(char_prec, 4),
        "平均上下文字符": round(used),
    }


def run_grid(root: Path | None = None, *, top_ks=TOP_KS,
             max_chars_list=MAX_CHARS, dataset=None) -> dict:
    root = Path(root or config.RAG_ROOT)
    dataset = dataset or RAG_EVAL_SET
    issues = validate_dataset()
    if issues:
        raise ValueError("评测集自检未通过：" + "; ".join(issues))

    # 检索一次取最大 top_k，各格复用前缀（build_context 自己会按分数重排+去重）。
    max_top_k = max(top_ks)
    per_query: dict[str, list] = {}
    with tempfile.TemporaryDirectory(prefix="rag-grid-") as folder:
        store = RagStore(Path(folder) / "grid.db")
        try:
            sync(root, store)
            for item in dataset:
                per_query[item["q"]] = rag_search(store, item["q"], top_k=max_top_k)
        finally:
            store.close()

    cells: dict[tuple[int, int], list[dict]] = {
        (tk, mc): [] for tk in top_ks for mc in max_chars_list
    }
    for item in dataset:
        gold = set(item["gold"])
        all_hits = per_query[item["q"]]
        for tk in top_ks:
            for mc in max_chars_list:
                _packed, _cits, picked = build_context(all_hits[:tk], max_chars=mc)
                names = [p.document.replace("\\", "/") for p in picked]
                texts = [p.text for p in picked]
                used = sum(len(t) + 40 for t in texts)
                gold_chars = sum(len(t) for t, nm in zip(texts, names) if nm in gold)
                hit5 = bool(set(names[:5]) & gold)
                rr = 0.0
                for rank, nm in enumerate(names, 1):
                    if nm in gold:
                        rr = 1.0 / rank
                        break
                cells[(tk, mc)].append({
                    "q": item["q"],
                    "difficulty": item["difficulty"],
                    "gold": sorted(gold),
                    "picked": names,
                    "hit5": int(hit5),
                    "rr": rr,
                    "ctx_precision": (len(set(names) & gold) / len(names)) if names else 0.0,
                    "used_chars": used,
                    "gold_chars": gold_chars,
                })

    grid = []
    for (tk, mc), rows in cells.items():
        row = {"top_k": tk, "max_chars": mc, **_cell_metrics(rows)}
        row["is_default"] = (tk, mc) == DEFAULT_CELL
        grid.append(row)

    return {
        "root": str(root),
        "query数": len(dataset),
        "网格": grid,
        "明细": {f"top{tk}_chars{mc}": rows for (tk, mc), rows in cells.items()},
    }


def print_grid(result: dict) -> None:
    print("\n" + "=" * 72)
    print(f"Context Precision 网格（dev 集 {result['query数']} 条，纯离线）")
    print("=" * 72)
    header = (f"{'top_k':>5} {'max_chars':>9} {'Hit@5':>7} {'MRR':>7} "
              f"{'上下文精度':>8} {'字符精度':>8} {'平均字符':>8}")
    print(header)
    print("-" * 72)
    for row in sorted(result["网格"], key=lambda r: (r["top_k"], r["max_chars"])):
        mark = "  ←默认" if row["is_default"] else ""
        print(f"{row['top_k']:>5} {row['max_chars']:>9} "
              f"{row['Hit@5(上下文)']:>7} {row['MRR(上下文)']:>7} "
              f"{row['上下文精度']:>8} {row['字符精度']:>8} "
              f"{row['平均上下文字符']:>8}{mark}")
    print("-" * 72)
    print("口径提醒：Hit@5/MRR 作用在**实际装进上下文的块**上（被预算裁掉的块")
    print("等于不存在）；留出集只能做最终选型确认，不许进本网格的调参循环。")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, default=Path("data/eval_reports"),
                        help="JSON 明细输出目录（默认 data/eval_reports）")
    parser.add_argument("--cell", type=int, nargs=2, metavar=("TOP_K", "MAX_CHARS"),
                        help="只算一格（校对用），如 --cell 8 3000")
    args = parser.parse_args()

    if args.cell:
        tk, mc = args.cell
        result = run_grid(top_ks=(tk,), max_chars_list=(mc,))
        print_grid(result)
        return 0

    result = run_grid()
    print_grid(result)
    if args.json:
        args.json.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = args.json / f"context_grid_{stamp}.json"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(f"明细已存：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
