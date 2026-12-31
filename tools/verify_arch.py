#!/usr/bin/env python3
"""零依赖个人软件架构与卫生体检门禁（verify_arch.py）.

检查项：
1. 根目录洁癖：拦截调试截图、临时脚本（tmp_* / _diff_* / _strip_*）、日志、备份目录；
2. 平铺拥挤度：单个源码/业务目录平铺文件 > max_flat（默认 8）时告警；
3. 文件行数上限 + 棘轮基线（tools/arch-baseline.json，只减不增）；
4. 危险代码指纹：裸 except: pass、空 catch {}、@ts-ignore、TS `: any` / `as any`；
5. L1+ 活体文档检查：确认 docs/MAP.md、docs/INBOX.md、STATUS.md 存在且未超长。

用法：
  python tools/verify_arch.py                  # 常规体检（违规退出码 1）
  python tools/verify_arch.py --init-baseline  # 存量老项目首次锁基线（只记录超标文件）
  python tools/verify_arch.py --tighten-baseline  # 单向收紧基线（绝不放宽）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

IGNORE_DIRS = {
    ".git", ".hg", ".svn", ".sandbox", ".venv", "venv", "node_modules",
    "dist", "build", ".next", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".godot", "coverage", ".ruff_cache",
}
CODE_EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".gd", ".css"}
JUNK_PATTERNS = [
    r"^screenshot-.*\.(png|jpg|jpeg|webp)$",
    r"^tmp_.*", r"^_diff_.*", r"^_strip_.*", r"^_swap_.*",
    r"^fix_.*\.py$", r"^chat_logs.*\.txt$", r"^test_out\.txt$",
    r"^test\.html$", r"^_bak_.*", r"^tmp$",
]
STALE_DIR_NAMES = {"old", "backup", "bak", "v1", "v2", "redesign", "legacy_tmp"}
BIG_FILE_BYTES = 5 * 1024 * 1024
DUP_SUFFIX_RE = re.compile(r"(?:[_-](?:v\d+|new|final|fixed|old|bak|copy)|\s*\(\d+\))$", re.IGNORECASE)
ASSET_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".mp3", ".wav", ".ogg", ".flac", ".mp4", ".webm", ".glb", ".gltf", ".vrm"}
TEXT_REF_EXTS = CODE_EXTS | {".html", ".json", ".yaml", ".yml", ".md", ".toml"}
FLAT_CHECK_EXCLUDES = {"docs", "archive", "tests", "tools", "adr", "tasks", ".github", "assets", "public", "img", "images"}
EMPTY_PY_EXCEPT_RE = re.compile(r"except\b[^:\n]*:\s*(?:#[^\n]*)?\n\s*pass\b")
EMPTY_JS_CATCH_RE = re.compile(r"catch\s*(?:\([^)]*\))?\s*\{\s*\}")
TS_ESCAPE_RE = re.compile(r"@ts-(?:ignore|nocheck)\b|(?::\s*any\b|\bas\s+any\b)")
DEFAULT_MAX_LINES = 250
HEAVY_MAX_LINES = 400
DEFAULT_MAX_FLAT = 8


def load_baseline(path: Path) -> dict[str, dict[str, int]]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_baseline(path: Path, data: dict[str, dict[str, int]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(sorted(data.items())), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def iter_files(root: Path) -> list[Path]:
    result: list[Path] = []
    for item in root.rglob("*"):
        if any(part in IGNORE_DIRS for part in item.relative_to(root).parts):
            continue
        if item.is_file():
            result.append(item)
    return result


def line_limit_for(rel: str) -> int:
    lower = rel.lower()
    if lower.startswith(("shared/", "contracts/")) or lower.endswith((".css",)):
        return HEAVY_MAX_LINES if not lower.endswith(".css") else 300
    return DEFAULT_MAX_LINES


def scan_file_metrics(path: Path, rel: str) -> dict[str, int]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    lines = text.count("\n") + (1 if text else 0)
    empty_catch = len(EMPTY_PY_EXCEPT_RE.findall(text)) if path.suffix == ".py" else len(EMPTY_JS_CATCH_RE.findall(text))
    ts_escape = len(TS_ESCAPE_RE.findall(text)) if path.suffix in {".ts", ".tsx"} else 0
    return {"lines": lines, "empty_catch": empty_catch, "ts_escape": ts_escape}


def is_junk_name(name: str) -> bool:
    return any(re.match(pat, name, flags=re.IGNORECASE) for pat in JUNK_PATTERNS)


def check_hygiene(root: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    seen_stale: set[str] = set()
    for item in sorted(root.iterdir()):
        if item.name not in IGNORE_DIRS and is_junk_name(item.name):
            errors.append(f"[ROOT-JUNK] 根目录发现疑似临时杂物 `{item.name}` -> 移入 tools/ 或 .sandbox/")
    for f in iter_files(root):
        rel = f.relative_to(root).as_posix()
        parts = f.relative_to(root).parts
        if "archive" not in parts and "tools" not in parts and len(parts) > 1 and is_junk_name(f.name):
            warnings.append(f"[SCATTERED-JUNK] `{rel}` 疑似临时文件 -> 移入 tools/ 或 .sandbox/")
        if "archive" not in parts and DUP_SUFFIX_RE.search(f.stem):
            warnings.append(f"[DUP-SUFFIX] `{rel}` 疑似重做残留分身 -> 覆写正式槽位并删旧稿")
        if f.stat().st_size > BIG_FILE_BYTES and "archive" not in parts:
            mb = f.stat().st_size / (1024 * 1024)
            warnings.append(f"[BIG-FILE] `{rel}` 体积 {mb:.1f}MB (>5MB) -> 确认是否应外置/移出仓")
        for idx, p in enumerate(parts[:-1]):
            if p.lower() in STALE_DIR_NAMES and "archive" not in parts[:idx]:
                stale_rel = "/".join(parts[: idx + 1])
                if stale_rel not in seen_stale:
                    seen_stale.add(stale_rel)
                    warnings.append(f"[STALE-DIR] 发现旧版本/备份目录 `{stale_rel}/` -> 请收进 docs/archive/ 或删除")
    return errors, warnings


def check_orphan_assets(root: Path, files: list[Path]) -> list[str]:
    assets = [f for f in files if f.suffix.lower() in ASSET_EXTS and any(p in {"assets", "public"} for p in f.relative_to(root).parts) and "archive" not in f.relative_to(root).parts]
    if not assets:
        return []
    corpus = "\n".join(f.read_text(encoding="utf-8", errors="ignore") for f in files if f.suffix.lower() in TEXT_REF_EXTS and "archive" not in f.relative_to(root).parts).lower()
    return [f"[ORPHAN-ASSET] `{a.relative_to(root).as_posix()}` 现役文本中 0 引用 -> 核实无动态拼接后清理" for a in assets if a.name.lower() not in corpus]


def check_flat_dirs(root: Path, max_flat: int) -> list[str]:
    warnings: list[str] = []
    dirs: dict[Path, int] = {}
    for f in iter_files(root):
        rel_parts = f.relative_to(root).parts
        if len(rel_parts) <= 1 or f.suffix not in CODE_EXTS | {".html"}:
            continue
        if any(p in FLAT_CHECK_EXCLUDES for p in rel_parts[:-1]):
            continue
        dirs[f.parent] = dirs.get(f.parent, 0) + 1
    for d, count in sorted(dirs.items()):
        if count > max_flat:
            rel_d = d.relative_to(root).as_posix()
            warnings.append(f"[FLAT-DIR] `{rel_d}/` 平铺了 {count} 个代码/页面文件（阈值 {max_flat}）-> 建议按业务域拆分")
    return warnings


def check_living_docs(root: Path) -> list[str]:
    issues: list[str] = []
    for required in ("STATUS.md", "docs/product/spec.md", "docs/architecture.md", "docs/MAP.md", "docs/INBOX.md"):
        if not (root / required).exists():
            issues.append(f"[DOCS] 缺少 `{required}`（L1+ 必备活体文档，须进 Git）")
    map_path = root / "docs/MAP.md"
    if map_path.exists():
        lines = len(map_path.read_text(encoding="utf-8", errors="ignore").splitlines())
        if lines > 120:
            issues.append(f"[DOCS] `docs/MAP.md` 当前 {lines} 行（建议 ≤ 100 行，超过 120 需瘦身）")
    return issues


def apply_ratchet(
    metrics: dict[str, dict[str, int]],
    baseline: dict[str, dict[str, int]],
    mode: str,
) -> tuple[list[str], list[str], dict[str, dict[str, int]]]:
    errors: list[str] = []
    tips: list[str] = []
    updated = {k: dict(v) for k, v in baseline.items()}

    for rel, m in sorted(metrics.items()):
        limit = line_limit_for(rel)
        caps = {"lines": limit, "empty_catch": 0, "ts_escape": 0}
        b = baseline.get(rel, {})
        if mode == "init":
            over = {k: v for k, v in m.items() if v > caps[k]}
            if over:
                updated[rel] = over
            continue
        for key, val in m.items():
            cap = caps[key]
            base_val = b.get(key)
            allowed = max(cap, base_val) if base_val is not None else cap
            if val > allowed:
                errors.append(f"[RATCHET] `{rel}` 的 {key}={val} 超过允许上限 {allowed}（标准 {cap}）")
            elif base_val is not None and val < base_val:
                if mode == "tighten":
                    if val <= cap:
                        updated.get(rel, {}).pop(key, None)
                    else:
                        updated[rel][key] = val
                else:
                    tips.append(f"[ratchet-tip] `{rel}` 的 {key} 已从 {base_val} 降至 {val}，可跑 --tighten-baseline 收紧")
        if mode == "tighten" and rel in updated and not updated[rel]:
            updated.pop(rel)

    if mode == "tighten":
        for stale in list(updated.keys()):
            if stale not in metrics:
                updated.pop(stale)
    return errors, tips, updated


def main() -> int:
    parser = argparse.ArgumentParser(description="个人软件工程架构与卫生体检门禁")
    parser.add_argument("--root", default=".", help="要检查的项目根目录")
    parser.add_argument("--max-flat", type=int, default=DEFAULT_MAX_FLAT, help="单目录平铺文件告警阈值")
    parser.add_argument("--init-baseline", action="store_true", help="首次生成棘轮基线（仅锁定存量超标）")
    parser.add_argument("--tighten-baseline", action="store_true", help="单向收紧棘轮基线（绝不放宽）")
    parser.add_argument("--skip-docs", action="store_true", help="L0 原型模式跳过 docs/ 检查")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    baseline_path = root / "tools/arch-baseline.json"
    baseline = load_baseline(baseline_path)

    all_files = iter_files(root)
    metrics: dict[str, dict[str, int]] = {}
    for f in all_files:
        if f.suffix not in CODE_EXTS or "archive" in f.relative_to(root).parts:
            continue
        rel = f.relative_to(root).as_posix()
        metrics[rel] = scan_file_metrics(f, rel)

    mode = "init" if args.init_baseline else ("tighten" if args.tighten_baseline else "check")
    ratchet_errors, tips, updated = apply_ratchet(metrics, baseline, mode)

    if mode in {"init", "tighten"}:
        save_baseline(baseline_path, updated)
        print(f"已更新基线 `{baseline_path.relative_to(root).as_posix()}`（共记录 {len(updated)} 个存量超标文件）")
        if mode == "init":
            return 0

    hygiene_errors, hygiene_warnings = check_hygiene(root)
    from arch_boundaries import check_module_boundaries
    boundary_errors = check_module_boundaries(root, all_files)
    errors = hygiene_errors + ratchet_errors + boundary_errors + ([] if args.skip_docs else check_living_docs(root))
    warnings = hygiene_warnings + check_orphan_assets(root, all_files) + check_flat_dirs(root, args.max_flat)

    for w in warnings:
        print(f"WARN  {w}")
    for t in tips:
        print(f"INFO  {t}")
    for e in errors:
        print(f"ERROR {e}")

    print(f"--- 体检完成：扫描 {len(metrics)} 个源码文件 | ERROR={len(errors)} | WARN={len(warnings)} ---")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
