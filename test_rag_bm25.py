"""BM25-lite 打分器（2026-10-12 起的默认打分）的验收测试。

锁四件事：
  1. 词频真的落库了（改造前 frequency 恒为 1，且检索时根本不读）；
  2. IDF 起作用 —— 稀有词命中的块必须压过"只命中高频噪声词"的大块；
  3. 老库能被 _migrate 补上 token_count 列（否则长度归一静默失效）；
  4. 打分器可切换、可回滚，未知取值明确报错。

用合成语料而不是真实 notes/，是为了让"稀有词 vs 高频词"这个判据可判定；
真实语料上的整体成绩锁在 test_rag_hybrid.py 的 BASELINE_* 一处。
"""

import sqlite3
import tempfile
from pathlib import Path

import pytest

import config
from rag.ingest import sync
from rag.models import tokenize
from rag.retriever import search
from rag.service import RetrievalService
from rag.store import RagStore

# 高频噪声词：几乎每篇笔记都会提到"模型/工具"
NOISE = "这个模块负责调用模型，并且把工具封装成接口。模型选错工具时会影响准确率。"
# 稀有短语只出现在一篇里
RARE_DOC = "端侧部署要盯的是显存水位线，超过阈值就得把上下文裁短。\n" + NOISE


def _write_corpus(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for i in range(10):
        (root / f"噪声笔记{i}.md").write_text(f"# 噪声笔记 {i}\n\n{NOISE}", encoding="utf-8")
    (root / "稀有笔记.md").write_text("# 显存水位线\n\n" + RARE_DOC, encoding="utf-8")


@pytest.fixture
def indexed():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "notes"
        _write_corpus(root)
        store = RagStore(Path(folder) / "t.db")
        sync(root, store)
        try:
            yield store
        finally:
            store.close()


# ---------- 1. 真实词频落库 ----------


def test_tokenize_reports_real_counts():
    toks = tokenize("模型模型模型 工具")
    assert toks.word_counts["模型"] == 0          # 中文不算"词面"，只进 n-gram
    assert toks.ngram_counts["模型"] == 3
    freq = toks.term_frequency()
    assert freq["g:模型"] == 3 and freq["g:工具"] == 1


def test_store_keeps_frequency_above_one(indexed):
    """改造前这里全是 1；BM25 的 TF 饱和项要求真实次数。"""
    rows = indexed._conn.execute(
        "SELECT frequency FROM chunk_terms WHERE term='g:模型'"
    ).fetchall()
    assert rows, "该 term 没落库"
    assert max(r["frequency"] for r in rows) > 1, [r["frequency"] for r in rows]


def test_chunk_token_count_is_filled(indexed):
    lengths, avg = indexed.token_length_stats()
    assert lengths and all(v > 0 for v in lengths.values())
    assert avg > 0


# ---------- 2. IDF 起作用 ----------


def test_rare_term_outranks_frequent_terms(indexed):
    """查询里的稀有词应当主导排序 —— 这是 BM25 相对纯覆盖率的本质区别。

    语料里 11 篇有"模型/工具"，只有 1 篇有"显存水位线"。
    legacy 的覆盖率公式按命中比例算，噪声大块能靠体量挤上来；
    bm25 给稀有词高 IDF，正确块应当排第一。
    """
    q = "显存水位线 模型 工具"
    hits = search(indexed, q, top_k=3, scorer="bm25")
    assert hits[0].document.endswith("稀有笔记.md"), [h.document for h in hits]


def test_idf_is_computed_from_doc_freq(indexed):
    """df 接口本身：噪声词落在 11 篇里，稀有词只落在 1 篇。"""
    terms = {t for t in tokenize("显存水位线").terms}
    df = indexed.term_doc_freq(terms)
    assert df, "稀有 term 查不到 df"
    assert max(df.values()) <= 4          # 稀有词的 chunk 分布很小
    noise_df = indexed.term_doc_freq(tokenize("模型").terms)
    assert max(noise_df.values()) > max(df.values())


# ---------- 3. 老库迁移 ----------


def test_migrate_adds_token_count_to_old_schema():
    """按改造前的 DDL 手工建一张没有 token_count 的 chunks 表，打开时应自动补列。"""
    with tempfile.TemporaryDirectory() as folder:
        db = Path(folder) / "old.db"
        conn = sqlite3.connect(str(db))
        conn.executescript(
            """
            CREATE TABLE documents (
              id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, content_hash TEXT NOT NULL,
              mtime_ns INTEGER NOT NULL, size_bytes INTEGER NOT NULL, status TEXT NOT NULL,
              updated_at TEXT NOT NULL);
            CREATE TABLE chunks (
              id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL, ordinal INTEGER NOT NULL,
              heading TEXT, start_line INTEGER NOT NULL, end_line INTEGER NOT NULL,
              content TEXT NOT NULL);
            CREATE TABLE chunk_terms (
              chunk_id INTEGER NOT NULL, term TEXT NOT NULL, frequency INTEGER NOT NULL,
              PRIMARY KEY(chunk_id, term));
            """
        )
        conn.commit()
        conn.close()

        store = RagStore(db)
        try:
            cols = {r["name"] for r in store._conn.execute("PRAGMA table_info(chunks)")}
            assert "token_count" in cols, cols
        finally:
            store.close()


# ---------- 4. 可切换 / 可回滚 ----------


def test_unknown_scorer_fails_loudly(indexed):
    with pytest.raises(ValueError):
        search(indexed, "显存水位线", scorer="nope")


def test_legacy_scorer_still_returns_citations(indexed):
    """回滚路径必须仍然带齐正文与行号 —— 引用 [C#] path:line-line 依赖这三样。"""
    for mode in ("bm25", "legacy"):
        hits = search(indexed, "显存水位线", top_k=2, scorer=mode)
        assert hits, mode
        h = hits[0]
        assert h.text and h.start_line >= 1 and h.end_line >= h.start_line and h.section


def test_default_scorer_is_bm25():
    assert config.RAG_SCORER == "bm25"


def test_service_paths_are_absolute():
    """默认服务的路径必须按项目根解析成绝对路径。

    ensure_index 现在每次进程首检都会 sync；若 db 路径跟着 cwd 漂移，
    从别的目录启动就会在脚下新建一份空索引并当作生产库同步。
    """
    svc = RetrievalService()
    try:
        assert Path(svc.db_path).is_absolute(), svc.db_path
        assert svc.root.is_absolute(), svc.root
    finally:
        svc.close()


def test_service_search_follows_config_scorer():
    """门面层不写死打分器：改 .env 的 RAG_SCORER 就能整体回滚。"""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "notes"
        _write_corpus(root)
        svc = RetrievalService(root=str(root), db_path=Path(folder) / "s.db")
        try:
            hits = svc.search("显存水位线 模型", top_k=3)
            assert hits[0].document.endswith("稀有笔记.md")
        finally:
            svc.close()
