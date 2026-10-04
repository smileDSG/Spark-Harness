"""RAG 对外门面。对应方案 P1 的 `rag/service.py`。

实现方案里约定的 RetrievalService 协议：
  sync(root) -> SyncReport
  search(query) -> list[SearchHit]
  build_context(query) -> {packed, pack(ContextPack), hits}

对外只暴露这一个入口；tools / agent_loop 都通过它访问检索能力，不直接碰 store/retriever。
"""

from __future__ import annotations

from pathlib import Path

import config

from . import ingest
from .context import build_context as _build_context
from .models import Citation, SearchHit
from .retriever import search as _search
from .store import RagStore


class RetrievalService:
    def __init__(self, root: str | None = None, db_path: str | None = None):
        self.root = Path(root or config.RAG_ROOT)
        self.db_path = db_path or config.RAG_DB_PATH
        self._store: RagStore | None = None
        self._synced_once = False
        # Wave 5：保存检索轨迹，供 agent_loop 发结构化 rag_retrieved / citation_emitted 事件。
        self._last_query: str | None = None
        self._last_hits: list = []
        self._retrieval_log: list = []  # 本次进程内按调用顺序累积 (query, hits)

    @property
    def store(self) -> RagStore:
        if self._store is None:
            self._store = RagStore(self.db_path)
        return self._store

    def sync(self) -> dict[str, int]:
        return ingest.sync(self.root, self.store)

    def close(self) -> None:
        if self._store is not None:
            self._store.close()
            self._store = None

    def ensure_index(self) -> None:
        """首次检索时若索引为空，自动同步一次（让工具开箱即用）。"""
        if not self._synced_once:
            if self.store.document_count() == 0:
                self.sync()
            self._synced_once = True

    def search(self, query: str, *, top_k: int = 8) -> list[SearchHit]:
        self.ensure_index()
        return _search(self.store, query, top_k=top_k)

    def build_context(
        self, query: str, *, top_k: int = 8, max_chars: int = 3000
    ) -> dict | None:
        hits = self.search(query, top_k=top_k)
        if not hits:
            return None
        self._last_query = query
        self._last_hits = hits
        self._retrieval_log.append((query, hits))
        packed, citations, picked = _build_context(hits, max_chars=max_chars)
        # 返回引擎自己的结构（rag.models.Citation / SearchHit）。
        # 转成 schemas.retrieval.ContextPack 的契约在 Wave 5 的 API 边界做，保持引擎无 pydantic 依赖。
        return {
            "packed": packed,
            "citations": citations,
            "hits": hits,
        }

    @property
    def retrieval_log(self) -> list:
        """本次运行累积的 (query, hits) 列表（agent_loop 用它发 citation_emitted）。"""
        return self._retrieval_log

    def last_retrieval(self) -> tuple | None:
        """返回最近一次 build_context 的 (query, hits)；没有则返回 None。"""
        if self._last_query is None:
            return None
        return self._last_query, self._last_hits

    def reset_retrieval_log(self) -> None:
        """清空本次运行的检索累积（在 run() 开始时调用，避免跨请求污染）。"""
        self._retrieval_log = []


_default_service: RetrievalService | None = None


def get_default_service() -> RetrievalService:
    """进程内单例：避免每次检索都重建 SQLite 连接与重复全量同步。"""
    global _default_service
    if _default_service is None:
        _default_service = RetrievalService()
    return _default_service
