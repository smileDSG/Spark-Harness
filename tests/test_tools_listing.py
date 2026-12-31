"""列表容量显示的定向回归（2026-10-04 v2 审计遗留项）。

问题：list_files / glob_files 把容量统一格式化成 KB，24 字节显示成 "0.0 KB"，
模型会把这当成"文件是空的"并据此答错（v2 复跑 4 条失败源于此）。
修复：`_human_size` 对 1 KB 以下用字节展示。本文件锁定该行为。

跑法：python -m pytest -q test_tools_listing.py（不需要模型服务）
"""

import shutil
from pathlib import Path

import tools

TEST_ROOT = Path(__file__).parent / "_tmp_listing_test"


def _fresh_dir():
    shutil.rmtree(TEST_ROOT, ignore_errors=True)
    TEST_ROOT.mkdir(parents=True)
    return TEST_ROOT


def test_human_size_boundaries():
    assert tools._human_size(0) == "0 B"
    assert tools._human_size(24) == "24 B"
    assert tools._human_size(999) == "999 B"
    assert tools._human_size(1000) == "1.0 KB"
    assert tools._human_size(1500) == "1.5 KB"
    assert tools._human_size(1_234_567) == "1.2 MB"


def test_list_files_shows_bytes_for_small_files():
    work = _fresh_dir()
    (work / "tiny.md").write_bytes(b"x" * 24)
    (work / "big.md").write_bytes(b"y" * 1500)
    orig_roots = tools.ACCESS_ROOTS
    tools.ACCESS_ROOTS = [*orig_roots, work.resolve()]
    try:
        with tools.use_work_dir(work):
            out = tools.tool_list_files("")
        assert "tiny.md  (24 B)" in out
        assert "big.md  (1.5 KB)" in out
        assert "0.0 KB" not in out
    finally:
        tools.ACCESS_ROOTS = orig_roots
        shutil.rmtree(TEST_ROOT, ignore_errors=True)


def test_glob_files_shows_bytes_for_small_files():
    work = _fresh_dir()
    (work / "a.md").write_bytes(b"z" * 7)
    orig_roots = tools.ACCESS_ROOTS
    tools.ACCESS_ROOTS = [*orig_roots, work.resolve()]
    try:
        with tools.use_work_dir(work):
            out = tools.tool_glob_files("*.md")
        assert "a.md  (7 B)" in out
        assert "0.0 KB" not in out
    finally:
        tools.ACCESS_ROOTS = orig_roots
        shutil.rmtree(TEST_ROOT, ignore_errors=True)
