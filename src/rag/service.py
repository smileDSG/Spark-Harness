"""RAG 对外门面。对应方案 P1 的 `rag/service.py`。

实现方案里约定的 RetrievalService 协议：
  sync(root) -> SyncReport
  search(query) -> list[SearchHit]
  build_context(query) -> {packed, pack(ContextPack), hits}

对外只暴露这一个入口；tools / agent_loop 都通过它访问检索能力，不直接碰 store/retriever。
"""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from pathlib import Path

import config

from . import ingest
from .context import build_context as _build_context
from .models import Citation, SearchHit
from .retriever import search as _search
from .store import RagStore

_RRF_K = 60


def _rrf_merge(a: list[SearchHit], b: list[SearchHit], *, top_k: int,
               weights: tuple[float, float] = (0.5, 0.5)) -> list[SearchHit]:
    """两路召回的加权 Reciprocal Rank Fusion：score = Σ w_i/(60+rank_i)。

    身份键用 (document, start_line)——同一块在两路里 rank 不同才要合分；
    confidence 取两路较大值（同一块对不同 query 的覆盖率不一样，门要用最公允的那个）。
    展示用 score 保留各路原始分数的较大值——RRF 合成值不是 BM25 口径，混进引用标注会误导。
    weights 默认等权（P3 改写双路）；P4 词法×向量按 dev 扫描定 0.7/0.3。
    """
    merged: dict[tuple[str, int], SearchHit] = {}
    fused: dict[tuple[str, int], float] = {}
    best_score: dict[tuple[str, int], float] = {}
    for path, w in ((a, weights[0]), (b, weights[1])):
        for rank, h in enumerate(path, start=1):
            key = (h.document, h.start_line)
            fused[key] = fused.get(key, 0.0) + w / (_RRF_K + rank)
            prev = merged.get(key)
            if prev is None or h.confidence > prev.confidence:
                merged[key] = h
            best_score[key] = max(best_score.get(key, 0.0), h.score)
    ordered = sorted(merged, key=lambda k: -fused[k])[:top_k]
    return [replace(merged[k], score=best_score[k]) for k in ordered]


class RetrievalService:
    def __init__(self, root: str | None = None, db_path: str | None = None):
        # 配置里 RAG_ROOT / RAG_DB_PATH 是相对路径，基准必须是项目根而不是进程 cwd：
        # ensure_index 现在每次进程首检都会 sync，若从别的目录启动，它会在那个目录下
        # 新建一份空索引并当成"生产库"来同步 —— 静默分裂出第二个知识库。
        project = config.PROJECT_DIR
        self.root = Path(root or config.RAG_ROOT)
        if not self.root.is_absolute():
            self.root = project / self.root
        self.db_path = str(db_path or config.RAG_DB_PATH)
        if not Path(self.db_path).is_absolute():
            self.db_path = str(project / self.db_path)
        self._store: RagStore | None = None
        self._lock = threading.RLock()
        self._synced_once = False
        self._last_sync_at = 0.0
        # Wave 5：保存检索轨迹，供 agent_loop 发结构化 rag_retrieved / citation_emitted 事件。
        self._last_query: str | None = None
        self._last_hits: list = []
        self._last_citations: list = []
        self._retrieval_log: list = []  # 本次进程内按调用顺序累积 (query, hits, citations)
        # 被拒答门拦下的尝试也要留痕：plan 模式实测会把步骤目标整句当 query
        # （45 字对话腔 → 置信度 0.041 < 门 0.062），次次被拒且不写日志，
        # 导致 agent_loop 发不出 rag_retrieved —— 评测端看到的是"0 检索"，
        # 与"根本没调工具"无法区分。gated 记录让这两种失败可以分开统计。
        self._last_gated: tuple | None = None  # (query, top1_confidence, hit_count)

    @property
    def store(self) -> RagStore:
        with self._lock:
            if self._store is None:
                self._store = RagStore(self.db_path)
            return self._store

    def sync(self) -> dict[str, int]:
        with self._lock:
            return ingest.sync(self.root, self.store)

    def close(self) -> None:
        with self._lock:
            if self._store is not None:
                self._store.close()
                self._store = None

    def ensure_index(self) -> None:
        """进程内首次检索同步一次，之后每 `RAG_SYNC_TTL_SECONDS` 秒最多再同步一次。"""
        with self._lock:
            now = time.monotonic()
            if self._synced_once and (now - self._last_sync_at) < config.RAG_SYNC_TTL_SECONDS:
                return
            try:
                self.sync()
            except OSError:
                pass
            self._synced_once = True
            self._last_sync_at = now

    def search(self, query: str, *, top_k: int = 6) -> list[SearchHit]:
        # top_k 默认 6：排名 6 名之后已饱和（见设计文档 §9.7）。
        with self._lock:
            self.ensure_index()
            return _search(self.store, query, top_k=top_k)

    def _vector_on(self) -> bool:
        """P4 开关判定：off=强制关；on/auto=依赖+模型可用才开（auto 静默、on 由调用侧兜底）。"""
        mode = getattr(config, "RAG_VECTOR", "auto")
        if mode == "off":
            return False
        from . import embedder
        if not embedder.available():
            return False
        # 库里没有嵌过向量的块（老库未回填/向量失败）→ 退词法，别让融合拿空路凑数
        embedded, total = self.store.embedded_chunk_count()
        return total > 0 and embedded == total

    def build_context(
        self, query: str, *, top_k: int = 6, max_chars: int = 3000,
        gate: float | None = None,
        rewrite: "callable | None" = None, rewrite_min_chars: int = 18,
    ) -> dict | None:
        """组装检索上下文；注入 `rewrite` 时原句与改写句双路 RRF 并集。"""
        with self._lock:
            hits = self.search(query, top_k=top_k)
            best_top1_conf = hits[0].confidence if hits else 0.0
            if rewrite is not None and len(query) >= rewrite_min_chars:
                try:
                    rw = str(rewrite(query) or "").strip()
                except Exception:
                    rw = ""  # 改写器失败不拖垮检索，退回单路
                if rw and rw != query:
                    rw_hits = self.search(rw, top_k=top_k)
                    if rw_hits:
                        best_top1_conf = max(best_top1_conf, rw_hits[0].confidence)
                    hits = _rrf_merge(hits, rw_hits, top_k=top_k)

            # P4 向量第三路自适应接入：词法弱于门槛才补位，缺依赖/模型静默退词法。
            vector_pass = False
            if self._vector_on() and best_top1_conf < config.RAG_VECTOR_FUSE_BELOW:
                try:
                    from . import embedder, vectors
                    qv = embedder.encode_one(query, is_query=True)
                    vec_hits = vectors.search(self.store, qv, top_k=top_k)
                except Exception:
                    vec_hits = []
                if vec_hits:
                    vector_pass = vectors.strong_hit(vec_hits, config.RAG_VECTOR_GATE,
                                                     config.RAG_VECTOR_MARGIN)
                    hits = _rrf_merge(hits, vec_hits, top_k=top_k,
                                      weights=(config.RAG_FUSION_LEX_W,
                                               1.0 - config.RAG_FUSION_LEX_W))
            # 拒答门按单路 top1 置信度最大值判定（避免 RRF 拉低置信度或 BM25 随库规模漂移）。
            threshold = config.RAG_GATE if gate is None else gate
            if not hits or (best_top1_conf < threshold and not vector_pass):
                self._last_gated = (query, round(best_top1_conf, 6), len(hits))
                return None
            self._last_gated = None
            packed, citations, picked = _build_context(hits, max_chars=max_chars, query=query)
            self._last_query = query
            self._last_hits = hits
            self._last_citations = citations
            self._retrieval_log.append((query, hits, citations))
            return {"packed": packed, "citations": citations, "hits": hits}

    @property
    def retrieval_log(self) -> list:
        """本次运行累积的 (query, hits, citations) 列表。

        agent_loop 用它发 citation_emitted，并交给 citation_grounding.audit 做引用对齐。
        """
        return self._retrieval_log

    def last_retrieval(self) -> tuple | None:
        """返回最近一次 build_context 的 (query, hits, citations)；没有则返回 None。"""
        if self._last_query is None:
            return None
        return self._last_query, self._last_hits, self._last_citations

    def last_gated(self) -> tuple | None:
        """最近一次 build_context 若被拒答门拦下，返回 (query, top1置信度, 命中数)。

        通过门时会被清成 None，所以"非 None"就等于"最近一次尝试是被拒的"——
        agent_loop 据此发 gated 事件，避免把上一次通过的旧命中当成本次结果。
        """
        return self._last_gated

    def reset_retrieval_log(self) -> None:
        """清空本次运行的检索累积（在 run() 开始时调用，避免跨请求污染）。"""
        self._retrieval_log = []
        self._last_gated = None


_default_service: RetrievalService | None = None


def get_default_service() -> RetrievalService:
    """进程内单例：避免每次检索都重建 SQLite 连接与重复全量同步。"""
    global _default_service
    if _default_service is None:
        _default_service = RetrievalService()
    return _default_service
