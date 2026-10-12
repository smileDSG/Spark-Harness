# -*- coding: utf-8 -*-
"""RAG 索引的运维入口 —— 手动同步、体检、排查"为什么搜不到"、重建。

为什么单独一个 CLI（而不是挂在 run.py 上）：
    run.py:53 的 main() 没有子命令分发，加进去要把整套 argparse 铺起来；
    而检索层的问题需要用**与 cwd 无关**的绝对路径来诊断 ——
    config.RAG_DB_PATH 与 RAG_ROOT 都是相对路径，进程在哪个目录启动，
    索引就落在哪里。本 CLI 统一按项目根解析，避免"我明明 sync 了怎么没生效"。

用法：
    python rag_admin.py status              # 索引体检（默认命令）
    python rag_admin.py sync                # 增量同步（hash 不变不重切）
    python rag_admin.py rebuild             # 删库重建（旧库改名留档，不删文件）
    python rag_admin.py probe 显存水位线     # 用当前索引检索，看分数与出处
    python rag_admin.py probe 显存 --why    # 附带为什么这些块排在这里
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from collections import Counter
from pathlib import Path

import config
from rag.ingest import (
    EXCLUDE_DIR_NAMES, EXCLUDE_NAME_PREFIXES, is_excluded, sync as ingest_sync,
)
from rag.retriever import search
from rag.store import RagStore

PROJECT = Path(__file__).parent.resolve()


def _abs(p: str | Path) -> Path:
    """相对路径一律按项目根解析 —— 索引位置不该随启动目录漂移。"""
    path = Path(p)
    return path if path.is_absolute() else (PROJECT / path)


def _open(db: Path, *, create: bool = True) -> RagStore:
    if not db.parent.exists():
        db.parent.mkdir(parents=True, exist_ok=True)
    if not db.exists() and not create:
        raise SystemExit(f"索引库不存在：{db}\n先跑一次 sync。")
    return RagStore(db)


# ---------------------------------------------------------------- status


def cmd_status(args) -> int:
    db = _abs(config.RAG_DB_PATH)
    root = _abs(config.RAG_ROOT)
    print(f"索引库   : {db}  ({db.stat().st_size if db.exists() else 0} 字节)")
    print(f"索引根   : {root}")
    print(f"打分器   : {config.RAG_SCORER}   同步 TTL: {config.RAG_SYNC_TTL_SECONDS}s")
    if not db.exists():
        print("索引还没建过，跑：python rag_admin.py sync")
        return 0

    store = _open(db, create=False)
    try:
        conn = store._conn
        docs = conn.execute("SELECT COUNT(*) FROM documents WHERE status='active'").fetchone()[0]
        chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        terms = conn.execute("SELECT COUNT(DISTINCT term) FROM chunk_terms").fetchone()[0]
        lengths, avg = store.token_length_stats()
        zero_len = sum(1 for v in lengths.values() if not v)
        updated = conn.execute("SELECT MAX(updated_at) FROM documents").fetchone()[0]
        print(f"文档     : {docs}    块: {chunks}    去重 term: {terms}")
        print(f"平均块长 : {avg:.0f} token    token_count 为 0 的块: {zero_len}"
              + ("   ← 整库都没有词统计，BM25 的长度归一退化成常数，跑 rebuild"
                 if lengths and zero_len == len(lengths) else ""))
        print(f"最后更新 : {updated}")

        # 按顶层目录看语料构成：跑分产物/测试残留一旦混进索引就是从这里发现的
        rows = conn.execute("SELECT path FROM documents WHERE status='active'").fetchall()
        dist = Counter(
            (Path(r["path"]).parts[0] + "/") if len(Path(r["path"]).parts) > 1 else "(根目录)"
            for r in rows
        )
        print("语料构成 :")
        for name, count in dist.most_common():
            print(f"  {count:>5}  {name}")

        # 磁盘上会被排除的文件（不改动它们，只是不进索引）
        if root.is_dir():
            excluded = [p for p in root.rglob("*")
                        if p.is_file() and is_excluded(p, root)]
            print(f"磁盘上被排除的文件: {len(excluded)}")
            print(f"  目录规则: {sorted(EXCLUDE_DIR_NAMES)}")
            print(f"  前缀规则: {list(EXCLUDE_NAME_PREFIXES)}")
    finally:
        store.close()
    return 0


# ---------------------------------------------------------------- sync / rebuild


def cmd_sync(args) -> int:
    db = _abs(config.RAG_DB_PATH)
    store = _open(db)
    try:
        report = _sync(store)
        _print_report(report, db)
    finally:
        store.close()
    return 0


def cmd_rebuild(args) -> int:
    """删库重建：把旧库改名留档，再从零 sync。

    为什么需要它：改的不只是数据行，还有 chunks.token_count 这类统计列，
    补丁式重算容易漏，全量重建最省事（当前库不到 300 KB）。
    笔记文件本身一个都不动 —— 索引是派生物，删了随时能再生。
    """
    db = _abs(config.RAG_DB_PATH)
    if db.exists():
        stamp = time.strftime("%Y%m%d_%H%M%S")
        backup = db.with_name(f"{db.name}.bak-{stamp}")
        db.rename(backup)
        print(f"旧索引留档：{backup}（确认新索引没问题后可自行删除）")
    store = _open(db)
    try:
        report = _sync(store)
        _print_report(report, db)
    finally:
        store.close()
    return 0


def _sync(store: RagStore) -> dict:
    root = _abs(config.RAG_ROOT)
    if not root.is_dir():
        raise SystemExit(f"索引根不存在：{root}")
    return ingest_sync(root, store)


def _print_report(report: dict, db: Path) -> None:
    print(json.dumps(report, ensure_ascii=False))
    conn = sqlite3.connect(str(db))
    try:
        docs = conn.execute("SELECT COUNT(*) FROM documents WHERE status='active'").fetchone()[0]
        chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        bad = conn.execute(
            "SELECT COUNT(*) FROM documents WHERE path LIKE '%自测%' OR path LIKE '%_latency_%'"
        ).fetchone()[0]
        print(f"当前索引：{docs} 篇 / {chunks} 块    残留(自测/跑分): {bad}")
        if bad:
            print("  ⚠ 排除规则挡不住已在索引里的旧文档？请核对 rag/ingest.py 的 EXCLUDE_*")
    finally:
        conn.close()


# ---------------------------------------------------------------- probe


def cmd_probe(args) -> int:
    db = _abs(config.RAG_DB_PATH)
    if not db.exists():
        raise SystemExit(f"索引库不存在：{db}\n先跑：python rag_admin.py sync")
    store = _open(db, create=False)
    try:
        if store.document_count() == 0:
            print("索引为空（或被排除规则清空），先跑 sync。")
            return 1
        hits = search(store, args.query, top_k=args.top_k, scorer=args.scorer)
        if not hits:
            print("没有任何命中 —— 换说法再试；若确认笔记里写了，"
                  "检查该文件是否被排除规则挡在索引外（见 status）。")
            return 0
        print(f"打分器 {args.scorer or config.RAG_SCORER}  query: {args.query}")
        for i, h in enumerate(hits, 1):
            print(f"{i:>2}. {h.score:>10.3f}  {h.document}:{h.start_line}-{h.end_line}"
                  f"  [{h.section}]")
            if args.why:
                head = (h.text or "").replace("\n", " ")[:90]
                print(f"     {head}…")
    finally:
        store.close()
    return 0


# ---------------------------------------------------------------- 入口


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd")

    p_status = sub.add_parser("status", help="索引体检")
    p_status.set_defaults(func=cmd_status)

    p_sync = sub.add_parser("sync", help="增量同步（hash 不变不重切）")
    p_sync.set_defaults(func=cmd_sync)

    p_rebuild = sub.add_parser("rebuild", help="删库重建（旧库留档）")
    p_rebuild.set_defaults(func=cmd_rebuild)

    p_probe = sub.add_parser("probe", help="用当前索引检索，看分数与出处")
    p_probe.add_argument("query")
    p_probe.add_argument("--top-k", type=int, default=8)
    p_probe.add_argument("--scorer", default=None, help="bm25 / legacy，默认取配置")
    p_probe.add_argument("--why", action="store_true", help="附带命中块正文开头")
    p_probe.set_defaults(func=cmd_probe)

    args = parser.parse_args(argv)

    if args.cmd is None:
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
