# -*- coding: utf-8 -*-
"""RAG 评测的**负例集** —— 库里确实没有答案的提问（P0b 门控标定的地基）。

为什么需要它：
    `rag_eval_dataset.py` 的 50 题设计要点第 1 条写明"每条 query 都基于真实存在的
    笔记内容手写"，全库没有一条负例。后果有两个：
      1. 拒答阈值无从标定 —— 只知道正例的分数长什么样，不知道负例的分数会虚多高；
      2. 无法度量"该拒的没拒"（幻觉入口）与"不该拒的拒了"（助手变笨）这两类错误。

为什么放在 dev 侧而不是 holdout：
    阈值是**调参**出来的，按 docs/obsidian/03-Skill工程手册.md 的治理口径
    （"development 用于调试；holdout 只用于最终选择"），标定只能用 dev 侧数据。
    holdout 仍然只在选型门跑一次。

两类负例缺一不可：
    off_domain：完全不相干的生活/其它技术问题。只测这类的"拒答率"会好看但没有意义
                —— 词面毫不重叠的问题任何打分器都给不出高分。
    near_miss ：与库同域、共享大量词面，但库里**没有这条答案**。这才是门控真正要挡的
                —— 打分器会给出可观的正分数，放任进 prompt 就是让模型硬编。

每条负例带 `absent_terms`：这些词应当在整个语料里搜不到。自检会真的去 grep，
所以将来某人补了一篇写了功耗的笔记，这条负例会被自检判为"已失效"，而不是悄悄失真。
"""

from __future__ import annotations

from pathlib import Path

import config
from rag.ingest import DEFAULT_SUFFIXES, is_excluded

NEG_SET = [
    # ---------- off_domain：库里没有这个领域的任何内容（10 条） ----------
    {"q": "红烧肉怎么做才不腻", "kind": "off_domain", "absent_terms": ["红烧肉", "不腻"]},
    {"q": "周末带小孩去哪爬山合适", "kind": "off_domain", "absent_terms": ["爬山", "小孩"]},
    {"q": "社保缴费基数怎么算", "kind": "off_domain", "absent_terms": ["社保", "缴费基数"]},
    {"q": "体检报告上血脂偏高要紧吗", "kind": "off_domain", "absent_terms": ["血脂", "体检报告"]},
    {"q": "发票开错了怎么红冲", "kind": "off_domain", "absent_terms": ["发票", "红冲"]},
    {"q": "木吉他怎么调音准", "kind": "off_domain", "absent_terms": ["吉他", "调音"]},
    {"q": "空调加氟大概多少钱", "kind": "off_domain", "absent_terms": ["空调", "加氟"]},
    {"q": "Excel 数据透视表怎么做", "kind": "off_domain", "absent_terms": ["透视表"]},
    {"q": "PyTorch 该装哪个版本", "kind": "off_domain", "absent_terms": ["PyTorch"]},
    {"q": "团队年会节目怎么排", "kind": "off_domain", "absent_terms": ["年会"]},

    # ---------- near_miss：同域同词面，但库里没写这个答案（12 条） ----------
    {"q": "代码提交前要跑哪个 lint 命令", "kind": "near_miss", "absent_terms": ["lint", "flake8"]},
    {"q": "本地服务的鉴权是怎么做的", "kind": "near_miss", "absent_terms": ["鉴权"]},
    {"q": "推理服务监听的 HTTP 端口是几号", "kind": "near_miss", "absent_terms": ["端口"]},
    {"q": "比赛怎么报名、报名费多少", "kind": "near_miss", "absent_terms": ["报名"]},
    {"q": "评审专家由谁组成", "kind": "near_miss", "absent_terms": ["评审"]},
    {"q": "比赛的奖金和奖杯怎么发", "kind": "near_miss", "absent_terms": ["奖金", "奖杯"]},
    {"q": "笔记库的标注员是谁", "kind": "near_miss", "absent_terms": ["标注员"]},
    {"q": "llama.cpp 用的哪个 release", "kind": "near_miss", "absent_terms": ["release"]},
    {"q": "Milvus 的副本集怎么配", "kind": "near_miss", "absent_terms": ["副本集"]},
    {"q": "LangChain 的 Retriever 接口怎么接", "kind": "near_miss", "absent_terms": ["接口怎么接"]},
    {"q": "评测集的分数是谁判的、评分细则在哪", "kind": "near_miss", "absent_terms": ["评分细则"]},
    {"q": "这套方案申请专利要写什么", "kind": "near_miss", "absent_terms": ["申请书"]},
]


def corpus_files(root=None) -> list[Path]:
    """按 rag.ingest 同一套规则列出真正会被索引的文件（与索引保持一致，不另起口径）。"""
    root = Path(root or config.RAG_ROOT)
    if not root.is_absolute():
        root = Path(__file__).parent.resolve() / root
    out = []
    for p in root.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in DEFAULT_SUFFIXES:
            continue
        if is_excluded(p, root):
            continue
        out.append(p)
    return out


def validate_negatives(root=None) -> list[str]:
    """自检：字段完整、kind 合法、`absent_terms` 在当前语料里确实搜不到。

    返回问题列表（空列表 = 通过）。某条负例失效（笔记里补了答案）会在这里报出来，
    并提示把该条移除或换词 —— 负例集必须跟着语料一起维护，否则门控是在对着
    一份已经有答案的库标定"该不该拒答"。
    """
    problems = []
    files = corpus_files(root)
    blobs = []
    for f in files:
        try:
            blobs.append(f.read_text(encoding="utf-8", errors="replace").lower())
        except OSError:
            continue
    for i, item in enumerate(NEG_SET):
        for key in ("q", "kind", "absent_terms"):
            if key not in item:
                problems.append(f"负例第 {i} 条缺字段 {key}")
        if item.get("kind") not in ("off_domain", "near_miss"):
            problems.append(f"负例第 {i} 条 kind 非法：{item.get('kind')}")
        for term in item.get("absent_terms", []):
            hit = any(term.lower() in blob for blob in blobs)
            if hit:
                problems.append(
                    f"负例已失效（语料里能找到「{term}」）：{item.get('q')} —— "
                    f"该条要移除或换掉 absent_terms"
                )
    if len(NEG_SET) < 15:
        problems.append(f"负例只有 {len(NEG_SET)} 条，建议 ≥15 且两类都有")
    kinds = {item.get("kind") for item in NEG_SET}
    if kinds != {"off_domain", "near_miss"}:
        problems.append(f"负例必须两类都有，当前只有 {sorted(kinds)}")
    return problems


if __name__ == "__main__":
    counts = {}
    for item in NEG_SET:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    print(f"负例集共 {len(NEG_SET)} 条：{counts}")
    print(f"参与校验的语料文件：{len(corpus_files())} 篇")
    issues = validate_negatives()
    if issues:
        print("自检发现问题：")
        for p in issues:
            print("  -", p)
        raise SystemExit(1)
    print("负例集自检通过 ✅（absent_terms 在语料里确实搜不到）")
