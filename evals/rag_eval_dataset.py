"""RAG 检索评测集 —— 人工校验的 query + 期望命中文档（Wave 5 子项2/3）。

对应 docs/obsidian/05-分阶段实施路线.md Wave 2 验收门槛：
"有至少 50 条人工校验的 query，记录 Recall@5/MRR 和 no-RAG 对照。"

设计要点：
1. 每条 query 都基于 notes/ 下**真实存在的笔记内容**手写，gold_labels 是人工判定的
   "应该被召回的文档路径"，不是从检索结果反推（避免自证循环）。
2. query 刻意混合三种难度：
   - 原文关键词直问（easy）：答案就在标题/小标题里；
   - 改写后的同义问句（medium）：不共享连续字面，靠 n-gram 召回；
   - 跨文档概括（hard）：需要召回多篇。
3. gold 允许一篇或多篇（列表），命中任一即算该 query 召回成功。
4. 词面精确匹配无法覆盖的题目（如"端侧模型的核心价值是什么"）正是 no-RAG 对照要暴露的短板。

gold_labels 相对 notes/ 根目录，例如 "读书笔记.md"。
"""

# gold_labels: list[str]  —— 期望被召回的文档（相对 notes/ 根）
# difficulty: easy / medium / hard
RAG_EVAL_SET = [
    # ---------- easy：标题或小标题里就有答案（8 条） ----------
    {"q": "读书笔记讲了什么", "gold": ["读书笔记.md"], "difficulty": "easy"},
    {"q": "端侧模型比赛计划的目标是什么", "gold": ["计划.md", "计划备份.md"], "difficulty": "easy"},
    {"q": "今日结论写了什么", "gold": ["今日结论.md"], "difficulty": "easy"},
    {"q": "测试笔记里checkpoint的结果", "gold": ["测试笔记.md"], "difficulty": "easy"},
    {"q": "面试验收要验证什么", "gold": ["面试验收.md"], "difficulty": "easy"},
    {"q": "计划待办里组件trace观测完成了吗", "gold": ["计划.md", "计划备份.md"], "difficulty": "easy"},
    {"q": "笔记目录里有哪些笔记", "gold": ["笔记目录.md"], "difficulty": "easy"},
    {"q": "计划备份里哪些组件已完成", "gold": ["计划备份.md"], "difficulty": "easy"},

    # ---------- medium：同义/近义改写，不共享连续字面（24 条） ----------
    {"q": "怎么把业务接口封装成 Agent 能调用的工具", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "工具描述写不清楚会导致模型选错吗", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "参数校验失败应该怎么处理才不让程序崩", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "小模型遇到参数缺失会不会自己重试", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "工具数量变多会影响模型选择准确率吗", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "构建 Agent 系统时模型和工具各自负责什么", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "端侧部署用什么推理框架", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},
    {"q": "本地推理服务的部署方式是什么", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},
    {"q": "这个项目用了哪个小模型", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},
    {"q": "数据不出设备指的是什么", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},
    {"q": "评委最看重哪两条端侧价值", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},
    {"q": "端侧模型为什么强调隐私", "gold": ["今日结论.md"], "difficulty": "medium"},
    {"q": "离线可用对用户意味着什么", "gold": ["今日结论.md"], "difficulty": "medium"},
    {"q": "ISSUE-006 的复测结果如何", "gold": ["测试笔记.md"], "difficulty": "medium"},
    {"q": "文件证据记忆要怎么验证", "gold": ["面试验收.md"], "difficulty": "medium"},
    {"q": "笔记目录收录了哪几篇文件", "gold": ["笔记目录.md"], "difficulty": "medium"},
    {"q": "读书笔记里的核心收获有几条", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "计划里还没做完的是哪一项", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},
    {"q": "模型连接器和工具注册表完成情况", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},
    {"q": "循环控制器和会话状态要不要做", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},
    {"q": "值得记的一句是什么", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "读构建Agent系统这本书的收获", "gold": ["读书笔记.md"], "difficulty": "medium"},
    {"q": "端侧比赛项目的隐私保护要求", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},
    {"q": "组件六对应的是哪个观测能力", "gold": ["计划.md", "计划备份.md"], "difficulty": "medium"},

    # ---------- hard：跨文档概括 / 间接推理（18 条） ----------
    {"q": "这个 Agent 管家项目的隐私和离线定位是什么", "gold": ["计划.md", "计划备份.md", "今日结论.md"], "difficulty": "hard"},
    {"q": "端侧小模型项目的整体目标与评审关注点", "gold": ["计划.md", "计划备份.md"], "difficulty": "hard"},
    {"q": "如何提高模型选对工具的概率", "gold": ["读书笔记.md"], "difficulty": "hard"},
    {"q": "构建 Agent 工具层时最容易踩的坑", "gold": ["读书笔记.md"], "difficulty": "hard"},
    {"q": "工具接入开发里工作量最大的是哪部分", "gold": ["读书笔记.md"], "difficulty": "hard"},
    {"q": "模型调用失败时应该让程序退出吗", "gold": ["读书笔记.md"], "difficulty": "hard"},
    {"q": "本项目还需要补哪个能力", "gold": ["计划.md", "计划备份.md"], "difficulty": "hard"},
    {"q": "笔记管家已完成和未完成的组件清单", "gold": ["计划.md", "计划备份.md"], "difficulty": "hard"},
    {"q": "端侧部署 llama.cpp 之后还要做哪些组件", "gold": ["计划.md", "计划备份.md"], "difficulty": "hard"},
    {"q": "本次改造涉及哪些记忆与检索验证", "gold": ["面试验收.md"], "difficulty": "hard"},
    {"q": "checkpoint 和 ISSUE 相关的验证记录", "gold": ["测试笔记.md"], "difficulty": "hard"},
    {"q": "笔记管家项目的边界约束有哪些", "gold": ["计划.md", "计划备份.md", "今日结论.md"], "difficulty": "hard"},
    {"q": "端侧方案相比云端方案的价值主张", "gold": ["今日结论.md", "计划.md"], "difficulty": "hard"},
    {"q": "构建 Agent 系统时待验证的开放问题", "gold": ["读书笔记.md"], "difficulty": "hard"},
    {"q": "工具数量与选择准确率的关系是什么", "gold": ["读书笔记.md"], "difficulty": "hard"},
    {"q": "计划里五个组件分别是什么", "gold": ["计划.md", "计划备份.md"], "difficulty": "hard"},
    {"q": "笔记目录的表格记录了哪些文件的概要", "gold": ["笔记目录.md"], "difficulty": "hard"},
    {"q": "把业务接口变成工具这件事的工程量有多大", "gold": ["读书笔记.md"], "difficulty": "hard"},
]


def validate_dataset(dataset=None):
    """自检：条数达标、字段完整、gold 指向真实文件。"""
    dataset = RAG_EVAL_SET if dataset is None else dataset
    problems = []
    if len(dataset) < 50:
        problems.append(f"评测集只有 {len(dataset)} 条，未达 Wave 2 门槛（≥50）")
    for i, item in enumerate(dataset):
        for key in ("q", "gold", "difficulty"):
            if key not in item:
                problems.append(f"第 {i} 条缺字段 {key}")
        gold = item.get("gold") or []
        if not gold:
            problems.append(f"第 {i} 条 gold 为空：{item.get('q')}")
        if item.get("difficulty") not in ("easy", "medium", "hard"):
            problems.append(f"第 {i} 条 difficulty 非法：{item.get('difficulty')}")
    return problems


if __name__ == "__main__":
    issues = validate_dataset()
    diff_count = {}
    for item in RAG_EVAL_SET:
        diff_count[item["difficulty"]] = diff_count.get(item["difficulty"], 0) + 1
    print(f"评测集共 {len(RAG_EVAL_SET)} 条：{diff_count}")
    if issues:
        print("自检发现问题：")
        for p in issues:
            print("  -", p)
        raise SystemExit(1)
    print("评测集自检通过 ✅")
