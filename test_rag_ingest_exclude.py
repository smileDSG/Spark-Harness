"""摄取排除规则（Wave 6 语料治理）的验收测试。

发现背景：notes/ 下 23 个文件里有 16 个是 test_editing.py 造的测试残留
（`_自测扫描_*.md` / `_自测编辑_*.md`），内容高度相似（"项目编号 A123 已完成"），
互相挤占 top 名额。排除后索引只剩 7 篇真实笔记。

重要边界：**排除只影响索引，不修改也不删除用户的文件**。
"""

import tempfile
from pathlib import Path

import config
from rag.ingest import EXCLUDE_DIR_NAMES, is_excluded, sync
from rag.store import RagStore


def _make(root: Path, names):
    for name in names:
        (root / name).write_text("内容", encoding="utf-8")


def test_excludes_self_test_residue_by_prefix():
    with tempfile.TemporaryDirectory() as f:
        root = Path(f)
        _make(root, [
            "_自测扫描_0928192546.md",
            "_自测编辑_0928192546.md",
            "_评测_T3_1.md",
            "真实笔记.md",
        ])
        assert is_excluded(root / "_自测扫描_0928192546.md", root) is True
        assert is_excluded(root / "_自测编辑_0928192546.md", root) is True
        assert is_excluded(root / "_评测_T3_1.md", root) is True
        assert is_excluded(root / "真实笔记.md", root) is False


def test_excludes_noise_directories():
    with tempfile.TemporaryDirectory() as f:
        root = Path(f)
        for d in (".git", "node_modules", "__pycache__"):
            (root / d).mkdir()
            (root / d / "a.md").write_text("x", encoding="utf-8")
            assert is_excluded(root / d / "a.md", root) is True


def test_sync_skips_excluded_files():
    with tempfile.TemporaryDirectory() as f:
        root = Path(f) / "notes"
        root.mkdir()
        _make(root, ["_自测扫描_1.md", "_自测编辑_1.md", "计划.md", "读书笔记.md"])
        store = RagStore(Path(f) / "e.db")
        try:
            report = sync(root, store)
            assert report["excluded"] == 2
            assert report["scanned"] == 2
            paths = {d.path for d in store.all_documents()}
            assert "_自测扫描_1.md" not in paths
            assert "计划.md" in paths
        finally:
            store.close()


def test_exclusion_can_be_disabled_for_debugging():
    """排查"某文件为什么搜不到"时需要能临时关掉排除。"""
    with tempfile.TemporaryDirectory() as f:
        root = Path(f) / "notes"
        root.mkdir()
        _make(root, ["_自测扫描_1.md", "计划.md"])
        store = RagStore(Path(f) / "e.db")
        try:
            report = sync(root, store, use_exclude=False)
            assert report["excluded"] == 0
            assert report["scanned"] == 2
        finally:
            store.close()


def test_excluded_files_are_not_deleted_from_disk():
    """铁律：排除只是不进索引，磁盘上的文件必须原样保留。"""
    with tempfile.TemporaryDirectory() as f:
        root = Path(f) / "notes"
        root.mkdir()
        residue = root / "_自测扫描_1.md"
        residue.write_text("项目编号 A123 已完成", encoding="utf-8")
        store = RagStore(Path(f) / "e.db")
        try:
            sync(root, store)
            assert residue.is_file(), "排除规则绝不能删除用户文件"
            assert residue.read_text(encoding="utf-8") == "项目编号 A123 已完成"
        finally:
            store.close()


def test_real_notes_corpus_is_mostly_clean():
    """回归守卫：真实语料里测试残留应当被排除，真实笔记全部保留。"""
    root = Path(config.RAG_ROOT)
    if not root.is_dir():
        return
    kept = [
        p.name for p in root.rglob("*.md")
        if p.is_file() and not is_excluded(p, root)
    ]
    assert kept, "至少应保留若干真实笔记"
    assert not any(n.startswith("_自测") for n in kept), kept


def test_exclude_dir_names_cover_common_noise():
    for name in (".git", "node_modules", "__pycache__"):
        assert name in EXCLUDE_DIR_NAMES
