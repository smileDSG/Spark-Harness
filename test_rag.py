# -*- coding: utf-8 -*-
"""RAG v1 验收测试。对应方案 P1 验收清单：
切片 / hash 增量 / 中文检索 / 去重 / 预算 / 引用校验 / 删除清理，并保存 no-RAG 基线对照。

纯标准库运行（rag 包不依赖 pydantic），用临时目录，不污染项目数据。
"""

import re
import tempfile
from pathlib import Path

from rag.chunker import chunk_text
from rag.service import RetrievalService


# ---------- 测试样本 ----------

SAMPLE = {
    "notes/图片插入.md": (
        "# 在笔记里插入图片\n\n"
        "想在笔记正文里放一张图，可以用 Markdown 的图片语法。\n"
        "标准的写法是感叹号加方括号再跟圆括号：![替代文字](图片路径)。\n"
        "本地图片建议放在同一目录下，用相对路径引用最稳。\n"
    ),
    "notes/任务规划.md": (
        "# 任务规划方法\n\n"
        "把大目标拆成可执行的小步骤，每步写明交付物与验收标准。\n"
        "每天只看当前这一步，避免被长远目标压垮。\n"
        "周度回顾时再决定下一步往哪走。\n"
    ),
    "notes/读书笔记.md": (
        "# 读书笔记写法\n\n"
        "读一章就记一章，记录核心观点和自己异议。\n"
        "用引用块标明原文出处，方便日后回查。\n"
        "定期把零散笔记归并成一篇主题总结。\n"
    ),
}


def _write_sample(root: Path):
    for rel, text in SAMPLE.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


# ---------- 工具：no-RAG 关键词基线 ----------

def _keyword_hit(root: Path, query: str) -> bool:
    """朴素关键词扫描：query 作为子串出现在任一文件即算命中。"""
    q = query.replace(" ", "")
    for p in root.rglob("*.md"):
        if q and q in p.read_text(encoding="utf-8"):
            return True
    return False


# ---------- 测试 ----------

def test_chunk_text():
    md = "# 标题一\n第一行内容\n第二行内容\n\n# 标题二\n另一段\n"
    chunks = chunk_text(md)
    assert len(chunks) >= 2, "至少切出两块"
    # 行号连续且正确
    assert chunks[0].start_line == 1
    # 标题二之后的块应带上「标题二」
    assert any(c.heading == "标题二" for c in chunks)
    # 单块不超过硬上限太多
    for c in chunks:
        assert len(c.content) <= 1000, f"块过大: {len(c.content)}"
    print("  ✅ 切片：行号/标题/上限正确")


def test_hash_incremental():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d) / "notes"
        _write_sample(root)
        db = Path(d) / "rag.db"
        svc = RetrievalService(root=root, db_path=db)

        r1 = svc.sync()
        assert r1["added"] == len(SAMPLE), r1
        doc_count = svc.store.document_count()
        assert doc_count == len(SAMPLE)

        # 第二次同步：无变化 -> 不增不改
        r2 = svc.sync()
        assert r2["added"] == 0 and r2["updated"] == 0, r2
        assert svc.store.document_count() == doc_count

        # 改一个文件 -> 只更新 1 个
        f = root / "notes/任务规划.md"
        f.write_text(f.read_text(encoding="utf-8") + "\n补充一行新内容。\n", encoding="utf-8")
        r3 = svc.sync()
        assert r3["updated"] == 1 and r3["added"] == 0, r3
        assert svc.store.document_count() == doc_count
        svc.close()
    print("  ✅ hash 增量：无变化不重切，变化只更新")


def test_chinese_retrieval():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d) / "notes"
        _write_sample(root)
        db = Path(d) / "rag.db"
        svc = RetrievalService(root=root, db_path=db)
        svc.sync()

        # 同义短问句：query 里没有「图片」「Markdown」原词组合，但字符大量重叠
        hits = svc.search("怎么在笔记里放一张图")
        assert hits, "应召回图片插入笔记"
        top = hits[0]
        assert "图片插入" in top.document, top.document
        assert top.score > 0

        ctx = svc.build_context("怎么在笔记里放一张图")
        assert ctx, "应返回上下文"
        packed = ctx["packed"]
        assert "[C1]" in packed, "应带 [C#] 引用"
        assert re.search(r"\[C1\]\s*notes/图片插入\.md:\d+-\d+", packed), packed[:120]
        svc.close()
    print("  ✅ 中文检索：同义问句命中 + [C#] 引用")


def test_dedupe_and_budget():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d) / "notes"
        root.mkdir(parents=True, exist_ok=True)
        # 造一个会被多篇命中的 query 场景：复制相似内容
        (root / "a.md").write_text("# 主题\n" + "规律复盘方法很重要。\n" * 50, encoding="utf-8")
        (root / "b.md").write_text("# 主题\n" + "规律复盘方法很重要。\n" * 50, encoding="utf-8")
        db = Path(d) / "rag.db"
        svc = RetrievalService(root=root, db_path=db)
        svc.sync()
        ctx = svc.build_context("规律复盘方法", max_chars=1500)
        packed = ctx["packed"]
        # 去重：同一 (doc, start_line) 不重复
        cites = re.findall(r"\[C(\d+)\]", packed)
        assert len(cites) == len(set(cites)), "引用不应重复"
        # 预算：拼装文本不超过上限太多
        assert len(packed) <= 2000, len(packed)
        svc.close()
    print("  ✅ 去重与预算：引用唯一 + 长度受控")


def test_near_dup_fold():
    """P5 内容级折叠：跨文档整篇复制的块只保留高分一份（计划.md/计划备份.md 场景）。"""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d) / "notes"
        root.mkdir(parents=True, exist_ok=True)
        body = "# 计划\n用 Spark-X2.5-4B 做本地笔记管家，核心要求数据不出设备。\n" + \
               "组件清单：工具注册表已完成。会话记忆已完成。评委看重离线可用与隐私保护。\n" * 3
        (root / "计划.md").write_text(body, encoding="utf-8")
        (root / "计划备份.md").write_text(body, encoding="utf-8")
        (root / "别.md").write_text("# 别\n向量数据库的选型要看过滤性能与运维复杂度的平衡。\n", encoding="utf-8")
        svc = RetrievalService(root=root, db_path=Path(d) / "rag.db")
        svc.sync()
        docs = [c.document for c in svc.build_context("笔记管家 数据不出设备")["citations"]]
        assert not ("计划.md" in docs and "计划备份.md" in docs), f"整篇复制应被折叠: {docs}"
        # 点名豁免：query 写了文件名词面就不折
        docs2 = [c.document for c in
                 svc.build_context("计划备份里笔记管家 数据不出设备")["citations"]]
        assert "计划.md" in docs2 and "计划备份.md" in docs2, f"点名文件不得被折叠: {docs2}"
        svc.close()
    print("  ✅ P5 折叠：复制块只留一份 + 点名豁免")


def test_citation_resolvable():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d) / "notes"
        _write_sample(root)
        db = Path(d) / "rag.db"
        svc = RetrievalService(root=root, db_path=db)
        svc.sync()
        ctx = svc.build_context("怎么规划任务")
        packed = ctx["packed"]
        # 每个 [C#] 必须能反查到源文件真实行号区间
        for m in re.finditer(r"\[C(\d+)\]\s*([^:\n]+):(\d+)-(\d+)", packed):
            path, a, b = m.group(2), int(m.group(3)), int(m.group(4))
            src = (root / path).read_text(encoding="utf-8").splitlines()
            assert 1 <= a <= b <= len(src), f"行号越界 {path}:{a}-{b}"
        svc.close()
    print("  ✅ 引用校验：每个 [C#] 可反查真实行号")


def test_deletion_cleanup():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d) / "notes"
        _write_sample(root)
        db = Path(d) / "rag.db"
        svc = RetrievalService(root=root, db_path=db)
        svc.sync()
        # 用只属于「读书笔记.md」的独特短语，避免被其它文件的部分 n-gram 误命中
        assert any("读书笔记.md" in h.document for h in svc.search("读一章就记一章")), "删除前应命中读书笔记"

        # 删掉该文件再同步
        (root / "notes/读书笔记.md").unlink()
        r = svc.sync()
        assert r["deleted"] == 1, r
        # 删除后该文档不应再出现在任何命中里
        # （注意：泛化 query 的部分 n-gram 可能命中其它文件，这里只断言被删文档消失）
        remaining = svc.search("读一章就记一章")
        assert not any("读书笔记.md" in h.document for h in remaining), f"删除后旧 chunk 仍命中: {remaining}"
        svc.close()
    print("  ✅ 删除清理：删文件后旧 chunk 不命中")


def test_baseline_comparison():
    """保存 no-RAG（关键词扫描）基线：同义问句下 RAG 召回不应弱于关键词。"""
    golden = [
        ("怎么在笔记里放一张图", "notes/图片插入.md"),
        ("如何把大目标拆成小步骤", "notes/任务规划.md"),
        ("怎样记读书的要点", "notes/读书笔记.md"),
    ]
    with tempfile.TemporaryDirectory() as d:
        root = Path(d) / "notes"
        _write_sample(root)
        db = Path(d) / "rag.db"
        svc = RetrievalService(root=root, db_path=db)
        svc.sync()

        rag_hits = kw_hits = 0
        for query, expected in golden:
            if any(expected in h.document for h in svc.search(query)):
                rag_hits += 1
            if _keyword_hit(root, query):
                kw_hits += 1

        print(f"  基线对照：RAG 命中 {rag_hits}/{len(golden)}，关键词扫描命中 {kw_hits}/{len(golden)}")
        # RAG 至少要不弱于朴素关键词（这是"升级"的最低门槛）
        assert rag_hits >= kw_hits, f"RAG({rag_hits}) 弱于关键词({kw_hits})"
        svc.close()
    print("  ✅ 基线对照：RAG 召回不低于 no-RAG 关键词扫描")


if __name__ == "__main__":
    test_chunk_text()
    test_hash_incremental()
    test_chinese_retrieval()
    test_dedupe_and_budget()
    test_near_dup_fold()
    test_citation_resolvable()
    test_deletion_cleanup()
    test_p4_vector_paths()
    test_baseline_comparison()
    print("\n全部 RAG v1 验收测试通过 ✅")


def test_p4_vector_paths():
    """P4 向量路：存储往返、strong_hit 判据、自适应退场——全部不加载模型。"""
    from rag.models import Chunk, Document, SearchHit
    from rag.store import RagStore
    from rag.vectors import strong_hit
    from rag.service import RetrievalService

    with tempfile.TemporaryDirectory() as d:
        # 1) embedding 落库往返（伪造向量，不碰真模型）
        store = RagStore(Path(d) / "p4.db")
        did = store.upsert_document(Document(path="a.md", content_hash="h",
                                             mtime_ns=1, size_bytes=1,
                                             status="active", updated_at="t"))
        v = [0.0] * 512
        v[0] = 1.0
        store.replace_chunks(did, [Chunk(ordinal=1, heading="", start_line=1,
                                         end_line=2, content="x", embedding=v)])
        store.commit()
        rows = store.active_chunk_vectors()
        assert len(rows) == 1 and abs(rows[0][5][0] - 1.0) < 1e-6 and rows[0][6] == "x"
        emb, tot = store.embedded_chunk_count()
        assert (emb, tot) == (1, 1)
        store.close()
        print("  ✅ P4 存储往返：embedding 落库/读回/计数")

        # 2) strong_hit：cos 过线且 margin 拉开才算强命中（负例教训的固化）
        def hit(score):
            return SearchHit(document="d.md", text="t", start_line=1, end_line=1, score=score)
        assert strong_hit([hit(0.55), hit(0.45)], 0.50, 0.05) is True
        assert strong_hit([hit(0.55), hit(0.53)], 0.50, 0.05) is False   # margin 不足
        assert strong_hit([hit(0.48), hit(0.40)], 0.50, 0.05) is False   # cos 不足
        assert strong_hit([hit(0.60)], 0.50, 0.05) is True               # 单块库退化
        print("  ✅ P4 strong_hit：cos+margin 双条件")

        # 3) 自适应退场：词法置信 ≥ 门槛时不查向量（用哨兵捕捉 encode 调用）
        import rag.embedder as em
        root = Path(d) / "notes2"
        root.mkdir(parents=True, exist_ok=True)
        (root / "计划.md").write_text("# 计划\n端侧模型比赛目标：数据不出设备。" * 4, encoding="utf-8")
        calls = []
        orig = em.encode_one
        em.encode_one = lambda *a, **k: (calls.append(1), orig(*a, **k))[1]
        try:
            svc = RetrievalService(root=root, db_path=Path(d) / "p4s.db")
            svc.sync()
            if svc._vector_on():
                svc.build_context("数据不出设备 目标")   # 词法强命中
                assert calls == [], "词法强时不该动向量"
            svc.close()
        finally:
            em.encode_one = orig
        print("  ✅ P4 自适应：词法强时向量整路退场")
