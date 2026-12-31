"""RAG 包导出。

对应方案 P1：对外只暴露 `RetrievalService`（sync / search / build_context）与
`get_default_service`（按 config 构造的进程内单例，供 tools.tool_rag_search 直接调用），
内部子模块（models / store / ingest / retriever / context）不直接被外部依赖。
"""

from .service import RetrievalService, get_default_service
from .models import SearchHit, Citation

__all__ = ["RetrievalService", "SearchHit", "Citation", "get_default_service"]
