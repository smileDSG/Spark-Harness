"""RAG 留出集（holdout）治理的测试 —— Wave 6 补齐的隔离缺口。

文档要求（docs/obsidian/03-Skill工程手册.md）：
  "development 用于调试；regression 防止历史能力退化；holdout 只用于最终选择。
   不能让优化过程查看 holdout 答案。"

本测试锁住三件事：
  1. 留出集与开发集**无重复**（否则隔离形同虚设）；
  2. 留出集**规模与字段**合规；
  3. **真实水平基线**：留出集成绩显著低于开发集 —— 这个差距是必须记住的事实，
     不允许因为"看起来难看"就把留出集并入开发集重调。
"""

import tempfile
from pathlib import Path

import config
from eval_rag_retrieval import compute_metrics, evaluate
from rag.ingest import sync
from rag.retriever import search
from rag.store import RagStore
from rag_eval_dataset import RAG_EVAL_SET, validate_dataset
from rag_eval_holdout import HOLDOUT_SET, validate_holdout


# ---------- 隔离性 ----------


def test_holdout_has_no_overlap_with_dev_set():
    assert validate_holdout(dev_dataset=RAG_EVAL_SET) == []


def test_holdout_is_sufficiently_sized():
    assert len(HOLDOUT_SET) >= 15
    assert validate_holdout() == []


def test_holdout_covers_hard_cases():
    """留出集必须含 hard 题，否则测不出真实的天花板。"""
    levels = {i["difficulty"] for i in HOLDOUT_SET}
    assert "hard" in levels and "medium" in levels


def test_dev_set_still_meets_wave2_threshold():
    assert len(RAG_EVAL_SET) >= 50
    assert validate_dataset() == []


# ---------- 真实水平基线（诚实锁定） ----------


def _scores(dataset, **kwargs):
    with tempfile.TemporaryDirectory() as f:
        store = RagStore(Path(f) / "e.db")
        try:
            sync(Path(config.RAG_ROOT), store)
            rows = []
            for item in dataset:
                hits = search(store, item["q"], top_k=8, **kwargs)
                rows.append({
                    "gold": set(item["gold"]),
                    "retrieved": [h.document for h in hits],
                    "no_rag": [],
                })
            return compute_metrics(rows, 5)
        finally:
            store.close()


def test_holdout_is_harder_than_dev_set():
    """关键事实：留出集明显更难（真实水平低于开发集表现）。

    这个测试的作用是**防止自欺**：如果哪天两者接近，
    要么是留出集被偷偷并入开发集调过参，要么是开发集被改简单了 —— 两者都要警惕。
    """
    dev = _scores(RAG_EVAL_SET)
    hold = _scores(HOLDOUT_SET)
    assert hold["MRR"] < dev["MRR"], f"留出集 MRR={hold['MRR']} 未低于开发集 {dev['MRR']}"
    assert hold["Recall@5"] < dev["Recall@5"], (
        f"留出集 Recall={hold['Recall@5']} 未低于开发集 {dev['Recall@5']}"
    )


def test_holdout_baseline_does_not_regress():
    """把真实水平写成常量并锁定，任何"悄悄变好/变差"都要能被发现。

    记录值（2026-10-12 实测，默认打分器 bm25，语料 29 篇 = 7 篇真实笔记
    + 22 篇 RAG 面试笔记）：
        留出集 Recall@5 = 0.5556，MRR = 0.4352
    历史对照：2026-10-03 在"7 篇语料 + legacy 打分"下是 0.6111 / 0.4398。
    语料多了 22 篇同主题笔记后 Recall 掉了 0.056，但那是**语料构成**变化，
    不是算法退步 —— 同一份语料上 bm25 比 legacy 高很多（0.5556 vs 0.3889）。
    允许极小漂移（不同机器浮点差异），但不允许把开发集的成绩写进来冒充。
    断言取**下限**而不是精确相等：评测每次从 notes/ 磁盘重新 sync，编辑一篇笔记
    就会移动这些数字（同 test_rag_hybrid.py 的说明）。留出集按治理规定只在选型门跑，
    容差放一档（-0.05）以免把"语料变了"误报成"算法退步"。
    """
    hold = _scores(HOLDOUT_SET)
    assert hold["Recall@5"] >= 0.5556 - 0.05, hold
    assert hold["MRR"] >= 0.4352 - 0.05, hold


def test_reranker_gain_is_smaller_on_holdout():
    """诚实结论：绝对命中因子的开发集收益**不迁移**到留出集（噪声带内 ≈ 0）。

    因子属于 legacy 打分路径（bm25 模式不叠加它），所以这里显式钉住
    scorer=legacy，测的才是因子本身，而不是蹭默认打分器的数字。
    实测记录：
      - 2026-10-12（29 篇污染语料）：dev +0.0170，hold +0.0065 —— 当时判"缩水 62%"。
      - 2026-10-13（排除设计文档后 28 篇，一次性确认）：dev +0.0285，hold **-0.0028**，
        且 holdout MRR 随 w 增大不升反降（w=0/0.25/0.5 → 0.2380/0.2352/0.2292）。
        旧语料上的"可迁移收益"有一部分是在补偿污染本身；清洗后因子只剩 dev 幻象。
    因此断言从"hold 非负"改为"|hold| ≤ 1 条 query 的噪声带宽（1/18≈0.01）"，
    并据此**冻结该因子**：ABS_HIT_WEIGHT 维持 0.25 仅作回滚路径的兼容默认，
    不再投入调参（dev 曲线 0.4 见顶、0.5 候选被留出确认否决，证据链见 progress Phase 113）。
    """
    dev_delta = (_scores(RAG_EVAL_SET, scorer="legacy")["MRR"]
                 - _scores(RAG_EVAL_SET, scorer="legacy", abs_hit_weight=0.0)["MRR"])
    hold_delta = (_scores(HOLDOUT_SET, scorer="legacy")["MRR"]
                  - _scores(HOLDOUT_SET, scorer="legacy", abs_hit_weight=0.0)["MRR"])
    assert dev_delta > 0, "开发集应有正向收益"
    assert abs(hold_delta) <= 0.01, (
        f"留出集收益应停留在噪声带内（|Δ|≤0.01），实际 {hold_delta:+.4f} —— "
        "若显著为正/负，说明语料或因子变了，需重走 dev 扫描 + 一次性留出确认")
    assert hold_delta < dev_delta, (dev_delta, hold_delta)


# ---------- 评测器的留出集入口 ----------


def test_evaluate_supports_holdout_mode():
    result = evaluate(k=5, use_holdout=True)
    assert result["summary"]["query数"] == len(HOLDOUT_SET)
    # 检索策略对照也应存在
    assert "lexical" in result and "hybrid" in result


def test_evaluate_defaults_to_dev_set():
    result = evaluate(k=5)
    assert result["summary"]["query数"] == len(RAG_EVAL_SET)
