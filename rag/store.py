"""RAG SQLite 存储层。对应方案 P1 的 `rag/store.py`。

三张表（DDL 来自 docs/plans/2026-09-18-harness-rag-skill.md）：
  documents(path UNIQUE, content_hash, mtime_ns, size_bytes, status, updated_at)
  chunks(document_id FK, ordinal, heading, start_line, end_line, content)
  chunk_terms(chunk_id, term, frequency)   —— term 带 w:/g: 前缀区分词面与 n-gram

所有写操作走事务；摄取时先删旧 chunk 再插新，保证"hash 不变不重切、变了才重建"。
"""

from __future__ import annotations

import sqlite3
import time
from array import array
from collections.abc import Iterable
from pathlib import Path

from .models import Chunk, Document, tokenize


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY,
  path TEXT UNIQUE NOT NULL,
  content_hash TEXT NOT NULL,
  mtime_ns INTEGER NOT NULL,
  size_bytes INTEGER NOT NULL,
  status TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY,
  document_id INTEGER NOT NULL,
  ordinal INTEGER NOT NULL,
  heading TEXT,
  start_line INTEGER NOT NULL,
  end_line INTEGER NOT NULL,
  content TEXT NOT NULL,
  token_count INTEGER NOT NULL DEFAULT 0,
  embedding BLOB,
  FOREIGN KEY(document_id) REFERENCES documents(id)
);
CREATE TABLE IF NOT EXISTS chunk_terms (
  chunk_id INTEGER NOT NULL,
  term TEXT NOT NULL,
  frequency INTEGER NOT NULL,
  PRIMARY KEY(chunk_id, term)
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(document_id);
CREATE INDEX IF NOT EXISTS idx_terms_term ON chunk_terms(term);
"""


class RagStore:
    """对 SQLite 索引的读写封装。一个实例持有一条连接。"""

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._ensure_schema()

    def close(self) -> None:
        self._conn.close()

    def _ensure_schema(self) -> None:
        self._conn.executescript(_SCHEMA)
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        """给老库补上新列。CREATE TABLE IF NOT EXISTS 不会改已存在的表。

        生产库里那份 rag.db 建得比本次改造早，没有 token_count；
        不补列的话 BM25 的长度归一会静默退化成"所有块等长"。
        P4 同型问题：embedding 列也要走这里，老库补列后由 sync 回填。
        """
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(chunks)")}
        if "token_count" not in cols:
            self._conn.execute(
                "ALTER TABLE chunks ADD COLUMN token_count INTEGER NOT NULL DEFAULT 0"
            )
        if "embedding" not in cols:
            self._conn.execute("ALTER TABLE chunks ADD COLUMN embedding BLOB")

    # ---------- documents ----------

    def get_document(self, path: str) -> Document | None:
        row = self._conn.execute("SELECT * FROM documents WHERE path=?", (path,)).fetchone()
        return Document(**dict(row)) if row else None

    def all_documents(self) -> list[Document]:
        return [Document(**dict(r)) for r in self._conn.execute("SELECT * FROM documents").fetchall()]

    def document_count(self) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM documents WHERE status='active'").fetchone()[0]

    def upsert_document(self, doc: Document) -> int:
        self._conn.execute(
            """INSERT INTO documents(path, content_hash, mtime_ns, size_bytes, status, updated_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(path) DO UPDATE SET
                 content_hash=excluded.content_hash, mtime_ns=excluded.mtime_ns,
                 size_bytes=excluded.size_bytes, status=excluded.status,
                 updated_at=excluded.updated_at""",
            (doc.path, doc.content_hash, doc.mtime_ns, doc.size_bytes, doc.status, doc.updated_at),
        )
        return self._conn.execute("SELECT id FROM documents WHERE path=?", (doc.path,)).fetchone()[0]

    def delete_document(self, path: str) -> None:
        row = self._conn.execute("SELECT id FROM documents WHERE path=?", (path,)).fetchone()
        if not row:
            return
        self._delete_chunks_for(row[0])
        self._conn.execute("DELETE FROM documents WHERE id=?", (row[0],))

    # ---------- chunks ----------

    def _delete_chunks_for(self, doc_id: int) -> None:
        ids = [r[0] for r in self._conn.execute("SELECT id FROM chunks WHERE document_id=?", (doc_id,))]
        for cid in ids:
            self._conn.execute("DELETE FROM chunk_terms WHERE chunk_id=?", (cid,))
        self._conn.execute("DELETE FROM chunks WHERE document_id=?", (doc_id,))

    def replace_chunks(self, doc_id: int, chunks: list[Chunk]) -> None:
        """替换某文档的全部 chunk（先删后插，保证旧 chunk 与旧 term 不残留）。"""
        self._delete_chunks_for(doc_id)
        for c in chunks:
            toks = tokenize(c.content).term_frequency()
            blob = None
            if c.embedding is not None:
                blob = array("f", c.embedding).tobytes()
            cur = self._conn.execute(
                """INSERT INTO chunks(document_id, ordinal, heading, start_line, end_line,
                                      content, token_count, embedding)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (doc_id, c.ordinal, c.heading, c.start_line, c.end_line, c.content,
                 sum(toks.values()), blob),
            )
            cid = cur.lastrowid
            if toks:
                self._conn.executemany(
                    "INSERT OR IGNORE INTO chunk_terms(chunk_id, term, frequency) VALUES(?,?,?)",
                    [(cid, t, f) for t, f in toks.items()],
                )

    def get_chunk_doc(self, chunk_id: int):
        """取 chunk 详情 + 所属文档路径，供召回组装引用。"""
        row = self._conn.execute(
            "SELECT c.*, d.path FROM chunks c JOIN documents d ON d.id=c.document_id WHERE c.id=?",
            (chunk_id,),
        ).fetchone()
        if not row:
            return None
        chunk = Chunk(
            id=row["id"], document_id=row["document_id"], ordinal=row["ordinal"],
            heading=row["heading"] or "", start_line=row["start_line"],
            end_line=row["end_line"], content=row["content"],
        )
        return chunk, row["path"]

    # ---------- 检索支撑 ----------

    def active_chunk_vectors(self) -> list[tuple[int, str, int, int, str, list[float]]]:
        """P4 向量路：全量 active 块的归一化向量。

        返回 (chunk_id, document, start_line, end_line, heading, vec)。
        语料规模（330 块 × 512 维 ≈ 680KB）直接整表进内存做纯 Python 余弦完全够，
        不上 sqlite-vec/faiss —— 那是"块数上万"才需要的复杂度。
        """
        rows = self._conn.execute(
            """SELECT c.id, d.path, c.start_line, c.end_line, c.heading, c.embedding, c.content
               FROM chunks c JOIN documents d ON d.id = c.document_id
               WHERE d.status='active' AND c.embedding IS NOT NULL"""
        ).fetchall()
        out = []
        for r in rows:
            vec = array("f")
            vec.frombytes(r["embedding"])
            out.append((r["id"], r["path"], r["start_line"], r["end_line"],
                        r["heading"] or "", vec.tolist(), r["content"]))
        return out

    def embedded_chunk_count(self) -> tuple[int, int]:
        """(已嵌块数, active 总块数)——sync 诊断与"向量路是否回填完整"的探针。"""
        row = self._conn.execute(
            """SELECT SUM(CASE WHEN c.embedding IS NOT NULL THEN 1 ELSE 0 END), COUNT(*)
               FROM chunks c JOIN documents d ON d.id=c.document_id WHERE d.status='active'"""
        ).fetchone()
        return (row[0] or 0, row[1] or 0)

    def match_chunks(self, terms: set[str]) -> dict[int, list[str]]:
        """给定 term 集合，返回 chunk_id -> 命中的 term 列表。"""
        if not terms:
            return {}
        placeholders = ",".join("?" * len(terms))
        rows = self._conn.execute(
            f"SELECT chunk_id, term FROM chunk_terms WHERE term IN ({placeholders})",
            list(terms),
        ).fetchall()
        out: dict[int, list[str]] = {}
        for r in rows:
            out.setdefault(r["chunk_id"], []).append(r["term"])
        return out

    def chunk_count(self) -> int:
        """参与打分的全块数（BM25 的 N）。删掉的文档其 chunk 已随之移除。"""
        return self._conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]

    def term_doc_freq(self, terms: Iterable[str]) -> dict[str, int]:
        """给定 term，返回每个 term 落在多少个 chunk 里（df，算 IDF 用）。

        只查这次 query 命中的 term，不缓存全库 df：索引增量后缓存会静默变脏，
        而当前量级下一次 IN(...)+GROUP BY 比维护缓存更便宜。
        """
        term_list = list(terms)
        if not term_list:
            return {}
        placeholders = ",".join("?" * len(term_list))
        rows = self._conn.execute(
            f"SELECT term, COUNT(DISTINCT chunk_id) FROM chunk_terms "
            f"WHERE term IN ({placeholders}) GROUP BY term",
            term_list,
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def chunk_term_freq(self, chunk_ids: Iterable[int]) -> dict[int, dict[str, int]]:
        """一次取回若干 chunk 的真实词频（BM25 的 TF），避免逐块查询。"""
        id_list = list(chunk_ids)
        if not id_list:
            return {}
        placeholders = ",".join("?" * len(id_list))
        rows = self._conn.execute(
            f"SELECT chunk_id, term, frequency FROM chunk_terms "
            f"WHERE chunk_id IN ({placeholders})",
            id_list,
        ).fetchall()
        out: dict[int, dict[str, int]] = {}
        for r in rows:
            out.setdefault(r["chunk_id"], {})[r["term"]] = r["frequency"]
        return out

    def token_length_stats(self) -> tuple[dict[int, int], float]:
        """每个 chunk 的分词长度（token_count）+ 全库平均长度。"""
        rows = self._conn.execute("SELECT id, token_count FROM chunks").fetchall()
        lengths = {r["id"]: int(r["token_count"] or 0) for r in rows}
        n = len(lengths)
        avg = (sum(lengths.values()) / n) if n else 0.0
        return lengths, (avg if avg > 0 else 1.0)

    # ---------- 事务 ----------

    def commit(self) -> None:
        self._conn.commit()
