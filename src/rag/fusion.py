"""混合检索与 RRF 融合（Wave 6 第一个能力 Adapter）。

对应 docs/obsidian/05-分阶段实施路线.md Wave 6：
"按评测需要依次考虑本地 Embedding、混合检索/RRF、Reranker、MCP、Subagent、Plugin。
  每次加入一个能力 Adapter，保持上层 Interface 不变。"

为什么先做 RRF（而不是 Embedding）：
  Wave 5 的评测给出了真实基线 —— Recall@5 = 0.98 已经很高（说明召回不是瓶颈），
  但 hard 档 MRR 只有 0.7519（**排序**才是瓶颈：正确答案被排在后面）。
  RRF 用极小的改动改善排序，且不需要任何模型，零依赖、确定性、可复现。
  Embedding 反而要先解决"本地模型从哪来"的部署问题，收益/成本比不如 RRF。

RRF（Reciprocal Rank Fusion）原理：
  每个检索器给出自己的排名，融合分 = Σ 1 / (k + rank_i)。
  它只用**名次**不用**分数**，所以不需要归一化不同检索器的分数量纲 ——
  这是它比"加权求和分数"更稳健的原因（lexical 的分和向量相似度不可直接相加）。

本模块是纯函数 + 纯标准库，不依赖 pydantic，也不改动 rag 包既有检索器。
"""

from __future__ import annotations

from typing import Callable, Iterable

from .models import SearchHit

# RRF 的平滑常数：标准取值 60（出自 Cormack et al. 2009）。
# k 越大 → 越"平"（名次差异被压缩）；k 越小 → 越强调头部名次。
DEFAULT_RRF_K = 60


def rrf_fuse(
    ranked_lists: list[list[SearchHit]],
    *,
    k: int = DEFAULT_RRF_K,
    top_k: int = 8,
    weights: list[float] | None = None,
    same_file_max: int = 3,
) -> list[SearchHit]:
    """把多路检索结果按 RRF 融合，返回重排后的 SearchHit 列表。

    参数
    ----
    ranked_lists : 每路检索器的结果（已按各自分数排好序）。
    k            : RRF 平滑常数。
    top_k        : 最终返回条数。
    weights      : 各路权重，默认全 1。用于按检索器可信度加权。
    same_file_max: 同一文件最多贡献几块（沿用 v1 的收敛策略，防单文件垄断）。

    返回
    ----
    融合分写回 hit.score，并按融合分降序返回。命中的 chunk 文本从任一路取。
    """
    if not ranked_lists:
        return []

    fused: dict[tuple[str, int], dict] = {}
    for idx, hits in enumerate(ranked_lists):
        weight = 1.0
        if weights is not None and idx < len(weights):
            weight = float(weights[idx])
        for rank, hit in enumerate(hits, start=1):
            key = (hit.document, hit.start_line)
            slot = fused.get(key)
            contribution = weight / (k + rank)
            if slot is None:
                fused[key] = {
                    "hit": hit,
                    "score": contribution,
                    "best_rank": rank,
                }
            else:
                slot["score"] += contribution
                # 保留名次更靠前的那次命中的分数，便于观察单路强度
                if rank < slot["best_rank"]:
                    slot["best_rank"] = rank
                    slot["hit"].score = max(slot["hit"].score, hit.score)

    ordered = sorted(fused.values(), key=lambda s: -s["score"])
    out: list[SearchHit] = []
    per_doc: dict[str, int] = {}
    for slot in ordered:
        hit: SearchHit = slot["hit"]
        if per_doc.get(hit.document, 0) >= same_file_max:
            continue
        per_doc[hit.document] = per_doc.get(hit.document, 0) + 1
        # 写回融合分（SearchHit 是 dataclass，直接改 score）
        hit.score = round(slot["score"], 8)
        out.append(hit)
        if len(out) >= top_k:
            break
    return out


def hybrid_search(
    store,
    query: str,
    *,
    retrievers: list[Callable[..., list[SearchHit]]],
    weights: list[float] | None = None,
    top_k: int = 8,
    rrf_k: int = DEFAULT_RRF_K,
) -> list[SearchHit]:
    """混合检索：多路检索器各自召回 → RRF 融合 → 重排。

    这是 Wave 6 的 Adapter 形态 —— 上层（service / tools）依然只调 `search`，
    只是这回的 search 内部走了多路融合，上层 Interface 完全不变。
    """
    ranked_lists: list[list[SearchHit]] = []
    for retriever in retrievers:
        try:
            hits = retriever(store, query, top_k=top_k)
        except TypeError:
            # 兼容不接受 top_k 的检索器签名
            try:
                hits = retriever(store, query)
            except Exception:
                hits = []
        except Exception:
            # 单路失败不应让整次检索崩掉：降级为"这一路没结果"，其余路照常融合。
            hits = []
        ranked_lists.append(list(hits or []))
    return rrf_fuse(
        ranked_lists,
        k=rrf_k,
        top_k=top_k,
        weights=weights,
    )


def explain_rrf(ranked_lists: list[list[SearchHit]], *, k: int = DEFAULT_RRF_K) -> list[str]:
    """把融合过程解释成人类可读的几行字，便于评测报告与面试讲解。"""
    lines = [f"RRF(k={k}) 融合："]
    for idx, hits in enumerate(ranked_lists, start=1):
        names = [f"{h.document}:{h.start_line}" for h in hits[:5]]
        lines.append(f"  检索器{idx} 前5：{', '.join(names) if names else '(无命中)'}")
    return lines
