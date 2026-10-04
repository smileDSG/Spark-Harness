"""RAG 检索离线评测器 —— Recall@5 / MRR + no-RAG 对照（Wave 5 子项2/3）。

用法：
    python eval_rag_retrieval.py                # 跑全量评测并打印成绩单
    python eval_rag_retrieval.py --k 5          # 指定 Recall@K 的 K（默认 5）
    python eval_rag_retrieval.py --json <path>  # 同时把明细写成 JSON（每次新文件）
    python eval_rag_retrieval.py --self-test    # 不建索引，用假 store 验证指标计算本身

指标定义（与 docs/obsidian/05 Wave 2 验收门槛一致）：
  - Recall@K：每条 query 的 top-K 召回文档里，命中任意一个 gold 文档即算召回成功；
              成功率 = 召回成功的 query 数 / 总 query 数。同时给出"多 gold 全中率"。
  - MRR (Mean Reciprocal Rank)：每条 query 第一个正确文档排名的倒数，取平均。
  - no-RAG 对照：同一批 query 走"纯关键词字面扫描"（search_files 的近似），
              用来量化 RAG 索引相对字面匹配的增益。

评测集是人工校验的固定集合（rag_eval_dataset.py），检索器是确定性 lexical，
所以整轮评测无需模型服务，结果可复现。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import config
from rag_eval_dataset import RAG_EVAL_SET, validate_dataset
from rag.fusion import hybrid_search
from rag.ingest import sync
from rag.phrase import search_phrase
from rag.retriever import search as rag_search
from rag.store import RagStore

PROJECT = Path(__file__).parent.resolve()


# ---------- no-RAG 对照：纯关键词字面扫描 ----------

_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _WS.sub("", text.lower())


def keyword_scan(root: Path, query: str, top_k: int = 5) -> list[str]:
    """no-RAG 基线：纯关键词字面扫描 —— 整篇文档里出现了查询子串才召回。

    这就是 search_files 的判定方式：没有 n-gram 切分、没有分词、没有行号定位，
    只能靠字面包含，因此对同义改写几乎无能为力（评测集里 50 条全是改写问句，
    整句命中的期望值接近 0 —— 这正是 RAG 索引要解决的缺口）。
    """
    q = _norm(query)
    if not q:
        return []
    hits = []
    for path in sorted(root.rglob("*.md")):
        try:
            content = _norm(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if q in content:
            hits.append(path.relative_to(root).as_posix())
        if len(hits) >= top_k:
            break
    return hits[:top_k]


# ---------- 指标计算 ----------


def _first_rank(ranked: list[str], gold: set[str]) -> int | None:
    """返回第一个命中 gold 的名次（1-based）；没命中返回 None。"""
    for idx, name in enumerate(ranked, 1):
        if name in gold:
            return idx
    return None


def compute_metrics(per_query: list[dict], k: int) -> dict:
    """从逐条明细算汇总指标。per_query 每项需含 retrieved(list) 与 gold(set)。"""
    total = len(per_query)
    if not total:
        return {"query数": 0}

    recall_hits = 0
    all_gold_hits = 0
    rrr_sum = 0.0
    no_rag_hits = 0

    for item in per_query:
        gold = item["gold"]
        top_k_names = item["retrieved"][:k]
        if set(top_k_names) & gold:
            recall_hits += 1
        if gold and gold.issubset(set(item["retrieved"])):
            all_gold_hits += 1
        rank = _first_rank(item["retrieved"], gold)
        if rank is not None:
            rrr_sum += 1.0 / rank
        if set(item.get("no_rag", [])[:k]) & gold:
            no_rag_hits += 1

    return {
        "query数": total,
        f"Recall@{k}": round(recall_hits / total, 4),
        "多gold全中率": round(all_gold_hits / total, 4),
        "MRR": round(rrr_sum / total, 4),
        f"no-RAG对照 Recall@{k}": round(no_rag_hits / total, 4),
        "RAG增益(绝对)": round((recall_hits - no_rag_hits) / total, 4),
    }


def _by_difficulty(per_query: list[dict], k: int) -> dict:
    out = {}
    for level in ("easy", "medium", "hard"):
        subset = [it for it in per_query if it.get("difficulty") == level]
        if subset:
            out[level] = compute_metrics(subset, k)
    return out


# ---------- 主评测 ----------


def evaluate(
    root: Path | None = None, *, k: int = 5, top_k: int = 8,
    use_holdout: bool = False,
) -> dict:
    """在临时索引上跑完整评测。返回含汇总、分难度与逐条明细的字典。

    Wave 6：同时跑三路对照，用真实数据判断混合检索/RRF 到底有没有收益：
      - `lexical`：v1 原生召回（基线）
      - `phrase`：第二路连续子串召回
      - `hybrid`：两路 RRF 融合

    use_holdout=True 时跑**留出集**（rag_eval_holdout.py）。
    重要：留出集只在"最终选型"时用，调参阶段跑它就等于自欺欺人 ——
    那 50 条开发集在 Wave 6 调 ABS_HIT_WEIGHT 时已被反复查看，不能再当留出。
    """
    root = Path(root or config.RAG_ROOT)
    issues = validate_dataset()
    if issues:
        raise ValueError("评测集自检未通过：" + "; ".join(issues))

    dataset = RAG_EVAL_SET
    holdout_problems = []
    if use_holdout:
        from rag_eval_holdout import HOLDOUT_SET, validate_holdout
        holdout_problems = validate_holdout(dev_dataset=RAG_EVAL_SET)
        if holdout_problems:
            raise ValueError("留出集自检未通过：" + "; ".join(holdout_problems))
        dataset = HOLDOUT_SET

    per_query: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="rag-eval-") as folder:
        store = RagStore(Path(folder) / "eval.db")
        try:
            sync(root, store)
            for item in dataset:
                q = item["q"]
                lex_hits = rag_search(store, q, top_k=top_k)
                phr_hits = search_phrase(store, q, top_k=top_k)
                hyb_hits = hybrid_search(
                    store, q,
                    retrievers=[rag_search, search_phrase],
                    top_k=top_k,
                )
                per_query.append({
                    "q": q,
                    "difficulty": item["difficulty"],
                    "gold": set(item["gold"]),
                    "retrieved": [h.document.replace("\\", "/") for h in lex_hits],
                    "phrase": [h.document.replace("\\", "/") for h in phr_hits],
                    "hybrid": [h.document.replace("\\", "/") for h in hyb_hits],
                    "no_rag": keyword_scan(root, q, top_k=k),
                    "top1": lex_hits[0].document if lex_hits else None,
                })
        finally:
            store.close()

    return {
        "k": k,
        "root": str(root),
        "summary": compute_metrics(per_query, k),
        "by_difficulty": _by_difficulty(per_query, k),
        "lexical": compute_metrics(
            [{**it, "retrieved": it["retrieved"]} for it in per_query], k),
        "phrase": compute_metrics(
            [{**it, "retrieved": it["phrase"]} for it in per_query], k),
        "hybrid": compute_metrics(
            [{**it, "retrieved": it["hybrid"]} for it in per_query], k),
        "details": [
            {
                "q": it["q"],
                "difficulty": it["difficulty"],
                "gold": sorted(it["gold"]),
                "retrieved": it["retrieved"],
                "phrase": it["phrase"],
                "hybrid": it["hybrid"],
                "no_rag": it["no_rag"],
                "命中": bool(set(it["retrieved"][:k]) & it["gold"]),
                "短语命中": bool(set(it["phrase"][:k]) & it["gold"]),
                "混合命中": bool(set(it["hybrid"][:k]) & it["gold"]),
            }
            for it in per_query
        ],
    }


def print_scorecard(result: dict) -> None:
    print("\n" + "=" * 56)
    print("RAG 检索评测成绩单")
    print("=" * 56)
    for key, value in result["summary"].items():
        print(f"  {key:<24} {value}")
    print("-" * 56)
    print("  分难度：")
    for level, metrics in result["by_difficulty"].items():
        k = result["k"]
        print(f"    [{level}] Recall@{k}={metrics[f'Recall@{k}']}  "
              f"MRR={metrics['MRR']}  "
              f"no-RAG={metrics[f'no-RAG对照 Recall@{k}']}")
    # ---- Wave 6：三路检索对照（用真实数据判断混合检索有没有收益）----
    k = result["k"]
    print("-" * 56)
    print("  检索策略对照：")
    for name, label in (("lexical", "v1 lexical"), ("phrase", "短语路"), ("hybrid", "RRF 混合")):
        m = result.get(name)
        if m:
            print(f"    {label:<12} Recall@{k}={m[f'Recall@{k}']}  MRR={m['MRR']}")


# ---------- 自检：不建索引，验证指标计算本身 ----------


def self_test() -> int:
    """喂人工构造的明细，验证 Recall/MRR/no-RAG 对照算得对。"""
    failures = 0

    def case(name, got, want):
        nonlocal failures
        if got != want:
            print(f"  ✗ {name}: 期望 {want}，实际 {got}")
            failures += 1
        else:
            print(f"  ✓ {name}")

    # 1) 命中 gold 在第 1 位 → Recall@5=1, MRR=1.0
    m = compute_metrics([
        {"gold": {"a.md"}, "retrieved": ["a.md", "b.md"], "no_rag": []},
    ], 5)
    case("首位命中 Recall@5", m["Recall@5"], 1.0)
    case("首位命中 MRR", m["MRR"], 1.0)
    case("首位命中 no-RAG=0", m["no-RAG对照 Recall@5"], 0.0)

    # 2) gold 排第 3 → MRR=1/3
    m = compute_metrics([
        {"gold": {"a.md"}, "retrieved": ["x.md", "y.md", "a.md"], "no_rag": []},
    ], 5)
    case("第3位命中 MRR", m["MRR"], round(1 / 3, 4))

    # 3) gold 排第 7，K=5 → 不算召回（Recall@5=0），但 MRR 仍按全序列算
    m = compute_metrics([
        {"gold": {"a.md"},
         "retrieved": ["1", "2", "3", "4", "5", "6", "a.md"], "no_rag": []},
    ], 5)
    case("超出K不召回", m["Recall@5"], 0.0)
    case("超出K但MRR按全序列", m["MRR"], round(1 / 7, 4))

    # 4) no-RAG 也能命中 → 对照拉平，增益为 0
    m = compute_metrics([
        {"gold": {"a.md"}, "retrieved": ["a.md"], "no_rag": ["a.md"]},
    ], 5)
    case("no-RAG也命中", m["no-RAG对照 Recall@5"], 1.0)
    case("增益为0", m["RAG增益(绝对)"], 0.0)

    # 5) 多 gold 全中
    m = compute_metrics([
        {"gold": {"a.md", "b.md"}, "retrieved": ["a.md", "b.md"], "no_rag": ["a.md"]},
    ], 5)
    case("多gold全中率", m["多gold全中率"], 1.0)

    print("-" * 56)
    print("指标自检通过 ✅" if failures == 0 else f"指标自检有 {failures} 处问题 ❌")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--k", type=int, default=5, help="Recall@K 的 K（默认 5）")
    parser.add_argument("--json", type=Path, default=None, help="把明细写成 JSON（每次新文件）")
    parser.add_argument(
        "--holdout", action="store_true",
        help="跑留出集（最终选型用；调参阶段禁止使用）",
    )
    parser.add_argument("--self-test", action="store_true", help="只验证指标计算，不建索引")
    args = parser.parse_args()
    if args.self_test:
        return 1 if self_test() else 0
    result = evaluate(k=args.k, use_holdout=args.holdout)
    if args.holdout:
        print("\n[留出集] 以下数字是最终选型依据，不是调参依据。")
    print_scorecard(result)
    if args.json:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = args.json if args.json.suffix == ".json" else args.json / f"rag_eval_{stamp}.json"
        if out.exists():
            out = out.with_name(f"{out.stem}_{stamp}{out.suffix}")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n明细已存：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
