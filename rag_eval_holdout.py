"""RAG 检索评测集的**留出集（holdout）** —— Wave 6 补齐的治理缺口。

为什么单独一个文件（这是治理要求，不是重复劳动）：
  docs/obsidian/03-Skill工程手册.md 明确要求
    "development 用于调试；regression 防止历史能力退化；holdout 只用于最终选择。
     不能让优化过程查看 holdout 答案。"
  docs/obsidian/05 Wave 6："自进化必须经过候选、隔离评测、安全门、人工发布和回滚。"

诚实声明（重要，不要误以为已有隔离）：
  `rag_eval_dataset.py` 里那 50 条 **在 Wave 6 调 `ABS_HIT_WEIGHT` 时已被反复查看**，
  属于"已污染的开发集"。**给它们打 holdout 标签是自欺欺人** ——
  真正的隔离要求 holdout 的题目必须是**调参时没看过答案**的。
  因此本文件是**事后新写**的一批 query：写定之后不再参与任何调参，
  只在"最终选型"这一步跑一次（对应 release/validate_eval_report 的 final_selection）。

真隔离的判定标准（可检验）：
  1. 本文件的题**不出现**在 rag_eval_dataset.py 里（无重复）；
  2. 调 ABS_HIT_WEIGHT / 指数 / RRF 权重时**不许**引用本文件；
  3. 只在候选版本准备发布前跑一次（final_selection=True）。

题目仍基于 notes/ 下 7 篇真实笔记手写，gold 为人工判定，不从检索结果反推。
覆盖刻意包含：
  - 与开发集同分布的题（保证可比性）；
  - 若干**语义更远**的改写（能暴露过拟合到开发集的问法）。
"""

HOLDOUT_SET = [
    # ---------- 与开发集同分布（可比性基线，8 条） ----------
    {"q": "端侧项目的隐私定位是什么", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},
    {"q": "工具层和模型层怎么分工", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "本地模型服务的部署进展", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},
    {"q": "读书笔记里对工具选择的判断", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "记忆机制方面做了哪些验证", "gold": ["面试验收.md"], "difficulty": "medium"},
    {"q": "笔记索引里关于计划的摘录", "gold": ["笔记目录.md"], "difficulty": "medium"},
    {"q": "端侧方案不依赖网络的价值", "gold": ["今日结论.md", "计划.md"], "difficulty": "hard"},
    {"q": "整个比赛项目还剩什么没做完", "gold": ["计划.md", "计划备份.md"], "difficulty": "hard"},

    # ---------- 语义更远的改写（暴露对开发集问法的过拟合，10 条） ----------
    {"q": "把能力清单里最后一项做完需要做什么", "gold": ["计划.md", "计划备份.md"], "difficulty": "hard"},
    {"q": "写工具说明时应该注意什么才能让模型少犯错", "gold": ["读书笔记.md"], "difficulty": "hard"},
    {"q": "报错信息该怎么给才不至于让流程中断", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "把这些能力封装成调用接口，麻烦大吗", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "小模型的稳定性还需要验证什么", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "给项目评审准备时该强调什么", "gold": ["计划.md", "计划备份.md"], "difficulty": "hard"},
    {"q": "云端方案做不到而本方案能做到的是什么", "gold": ["今日结论.md"], "difficulty": "hard"},
    {"q": "存了什么类型的文档", "gold": ["笔记目录.md"], "difficulty": "medium"},
    {"q": "跑通过哪些实机检查", "gold": ["测试笔记.md"], "difficulty": "medium"},
    {"q": "这套方案的适用场景是什么", "gold": ["计划.md", "今日结论.md"], "difficulty": "hard"},
]


def validate_holdout(dataset=None, dev_dataset=None):
    """自检：与开发集无重复、字段完整、难度合法。"""
    dataset = HOLDOUT_SET if dataset is None else dataset
    problems = []
    if len(dataset) < 15:
        problems.append(f"留出集只有 {len(dataset)} 条，建议 ≥15")
    for i, item in enumerate(dataset):
        for key in ("q", "gold", "difficulty"):
            if key not in item:
                problems.append(f"留出集第 {i} 条缺字段 {key}")
        if not item.get("gold"):
            problems.append(f"留出集第 {i} 条 gold 为空：{item.get('q')}")
        if item.get("difficulty") not in ("easy", "medium", "hard"):
            problems.append(f"留出集第 {i} 条 difficulty 非法：{item.get('difficulty')}")
    # 关键：不能与开发集重复，否则隔离形同虚设
    if dev_dataset is not None:
        dev_qs = {d["q"].strip() for d in dev_dataset}
        for item in dataset:
            if item["q"].strip() in dev_qs:
                problems.append(f"留出集与开发集重复：{item['q']}")
    return problems


if __name__ == "__main__":
    from rag_eval_dataset import RAG_EVAL_SET

    issues = validate_holdout(dev_dataset=RAG_EVAL_SET)
    diffs = {}
    for item in HOLDOUT_SET:
        diffs[item["difficulty"]] = diffs.get(item["difficulty"], 0) + 1
    print(f"留出集共 {len(HOLDOUT_SET)} 条：{diffs}")
    print(f"开发集 {len(RAG_EVAL_SET)} 条 / 留出集 {len(HOLDOUT_SET)} 条，"
          f"合计 {len(RAG_EVAL_SET) + len(HOLDOUT_SET)} 条")
    if issues:
        print("自检发现问题：")
        for p in issues:
            print("  -", p)
        raise SystemExit(1)
    print("留出集自检通过 ✅（与开发集无重复）")
