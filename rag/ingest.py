"""RAG 增量摄取。对应方案 P1 的 `rag/ingest.py`。

扫描索引根，按 hash + mtime 做增量：
- 新文件 / hash 变化 -> 重新切片 + 替换 chunk；
- 磁盘上已消失的文件 -> 删文档并清旧 chunk（保证删除后旧 chunk 不再命中）；
- hash 相同 -> 跳过，不重切。
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

from .chunker import chunk_text
from .models import Document

DEFAULT_SUFFIXES = {".md", ".txt", ".py", ".json", ".csv", ".log"}

# ---- 摄取排除（Wave 6 语料治理）----
# 实测发现：notes/ 下 23 个文件里有 16 个是测试自检残留（test_editing.py 造的
# `_自测扫描_*.md` / `_自测编辑_*.md`），内容高度相似（"项目编号 A123 已完成"），
# 互相挤占 top 名额，导致真实笔记被挤到 top5 之外 —— 评测中唯一失败的题
# 「本项目还需要补哪个能力」就是被这批残留顶掉的（gold 根本不在 top8 候选集内）。
# 这里按"文件名模式"排除，**不修改也不删除用户的文件**，只让索引不收它们。
# "00_RAG设计文档"是**关于本系统的元文档**，不是用户知识：实测它大段引用
# 考题原词（§9.5 讨论"工具说明/挑错工具"），BM25 排名压过真答案（读书笔记.md），
# T10 主题的检索被它整体劫走。评测集 37 条 gold 均不含它，排除无回归。
# 想撤回：从下面这个元组里删掉那一项再 sync 即可。
EXCLUDE_NAME_PREFIXES = ("_自测扫描_", "_自测编辑_", "_评测", "00_RAG设计文档",
                         "_run_python_")
# _latency_benchmark：延迟基准跑分留下的 fixture 与产物（187 个 .md，内容是
# "策略 A：保留上下文。"这类合成文本），不是知识。实测排除它们对评测指标一位
# 小数都不影响（与评测 query 词面不重叠），但会让索引白涨 193 个文档、
# 并在用户真问"上次跑分多少"时把合成 fixture 当知识回灌。
EXCLUDE_DIR_NAMES = {".git", "node_modules", "__pycache__", ".pytest_cache",
                     ".workbuddy", "_latency_benchmark", "workspace"}


def is_excluded(path: Path, root: Path) -> bool:
    """判断文件是否应当排除在索引之外。"""
    try:
        rel = path.relative_to(root)
    except ValueError:
        rel = path
    # 目录级排除
    for part in rel.parts[:-1]:
        if part in EXCLUDE_DIR_NAMES:
            return True
    name = path.name
    return any(name.startswith(prefix) for prefix in EXCLUDE_NAME_PREFIXES)


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


# 索引构建版本：切片/分词/嵌入算法一变就 +1。content_hash 把它揉进去，
# 旧块会在下一次 sync 整体重收 —— 否则 chunker 改了代码、生产库却因为
# "文件没变就跳过"继续用旧切片（P2 落地当天实际踩到：updated=0）。
# p4：向量路上线，全库重切片+重嵌入一次到位（330 块 CPU 约 30s）。
INDEX_BUILD_VERSION = "p4"


def _embed_chunks(chunks) -> None:
    """P4：给本批块补向量。开关 off 或依赖/模型缺失时静默跳过（纯词法照旧）。

    passage 侧文本带标题前缀（bge 官方建议，标题就是最强的检索上下文）；
    query 侧前缀在 embedder/vectors 调用处加，两侧口径在此分治。
    """
    import config
    from . import embedder
    mode = config.RAG_VECTOR
    if mode == "off" or not embedder.available():
        return
    try:
        texts = [f"{c.heading}\n{c.content}" if c.heading else c.content for c in chunks]
        vecs = embedder.encode(texts)
        for c, v in zip(chunks, vecs):
            c.embedding = v
    except Exception:
        if mode == "on":
            print("[ingest] RAG_VECTOR=on 但嵌入失败，本批退回纯词法")


def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(INDEX_BUILD_VERSION.encode("utf-8"))
    h.update(path.read_bytes())
    return h.hexdigest()


def sync(
    root,
    store,
    *,
    allowed_suffixes: set[str] | None = None,
    max_bytes: int = 1_000_000,
    use_exclude: bool = True,
) -> dict[str, int]:
    """扫描 root 并把变更同步进 store。

    返回 {scanned, added, updated, deleted, excluded}。
    use_exclude=False 可关闭排除规则（用于排查"某文件为什么搜不到"）。
    """
    root = Path(root)
    suffixes = allowed_suffixes or DEFAULT_SUFFIXES
    seen: set[str] = set()
    added = updated = excluded = 0

    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() not in suffixes:
            continue
        if use_exclude and is_excluded(p, root):
            excluded += 1
            continue
        if p.stat().st_size > max_bytes:
            continue

        rel = str(p.relative_to(root)).replace("\\", "/")
        seen.add(rel)

        h = _hash_file(p)
        existing = store.get_document(rel)
        if existing and existing.content_hash == h and existing.status == "active":
            continue  # hash 没变，跳过

        text = p.read_text(encoding="utf-8", errors="replace")
        chunks = chunk_text(text)
        _embed_chunks(chunks)
        doc = Document(
            path=rel,
            content_hash=h,
            mtime_ns=p.stat().st_mtime_ns,
            size_bytes=p.stat().st_size,
            status="active",
            updated_at=_now_iso(),
        )
        doc_id = store.upsert_document(doc)
        store.replace_chunks(doc_id, chunks)
        if existing:
            updated += 1
        else:
            added += 1

    # 磁盘上消失的文件：从索引里清掉
    deleted = 0
    for d in store.all_documents():
        if d.path not in seen and d.status == "active":
            store.delete_document(d.path)
            deleted += 1

    store.commit()
    return {
        "scanned": len(seen),
        "added": added,
        "updated": updated,
        "deleted": deleted,
        "excluded": excluded,
    }
