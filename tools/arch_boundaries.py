#!/usr/bin/env python3
"""架构适应度函数：跨模块深层偷引与循环依赖检查（零第三方依赖）.

检查项：
1. [DEEP-IMPORT] 拦截 `modules/A/...` 绕过 `modules/B` 公开入口（index / api / __init__）直引内部文件；
2. [CYCLE-DEP]   检测 `modules/` 业务域之间的循环依赖（如 A -> B -> A）。

报错消息附带明确“修复指令”，便于 AI Agent 在闭环中自动自愈。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

MODULE_PUBLIC_STEMS = {"index", "api", "__init__"}
JS_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue"}
JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[^'"]+?\s+from\s+)?|export\s+[^'"]+?\s+from\s+|require\s*\(\s*)['"]([^'"]+)['"]"""
)


def _module_of(rel_parts: tuple[str, ...]) -> str | None:
    if len(rel_parts) >= 3 and rel_parts[0] == "modules":
        return rel_parts[1]
    if len(rel_parts) >= 4 and rel_parts[0] == "src" and rel_parts[1] == "modules":
        return rel_parts[2]
    return None


def _normalize_target_parts(src_rel: Path, spec: str) -> tuple[str, ...] | None:
    """将 import 路径粗略规范化为相对仓库根的路径片段（仅识别指向 modules/ 的依赖）."""
    if spec.startswith("."):
        if src_rel.suffix == ".py":
            # Python 相对导入如 from ..auth.internal import x
            dots = len(spec) - len(spec.lstrip("."))
            rest = [p for p in spec.lstrip(".").split(".") if p]
            base = src_rel.parent
            for _ in range(max(dots - 1, 0)):
                base = base.parent
            return (base / Path(*rest)).parts if rest else base.parts
        resolved = (src_rel.parent / spec).as_posix()
        parts: list[str] = []
        for seg in resolved.split("/"):
            if seg in ("", "."):
                continue
            if seg == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(seg)
        return tuple(parts)
    if spec.startswith(("modules/", "src/modules/", "@/modules/")):
        cleaned = spec.removeprefix("@/")
        return tuple(p for p in cleaned.split("/") if p)
    if src_rel.suffix == ".py" and spec.startswith(("modules.", "src.modules.")):
        return tuple(spec.split("."))
    return None


def _extract_imports(file_path: Path) -> list[tuple[str, bool]]:
    """返回 (import_spec, is_from_alias) 列表；后者用于区分符号导入与子模块导入."""
    text = file_path.read_text(encoding="utf-8", errors="ignore")
    if file_path.suffix == ".py":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return []
        specs: list[tuple[str, bool]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                specs.extend((alias.name, False) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                prefix = "." * node.level
                mod = node.module or ""
                if mod:
                    specs.append((f"{prefix}{mod}", False))
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    if mod:
                        specs.append((f"{prefix}{mod}.{alias.name}", True))
                    else:
                        specs.append((f"{prefix}{alias.name}", False))
        return specs
    if file_path.suffix in JS_EXTS:
        return [(s, False) for s in JS_IMPORT_RE.findall(text)]
    return []


def _find_cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    cycles: list[list[str]] = []
    seen_keys: set[tuple[str, ...]] = set()
    state: dict[str, int] = {}
    stack: list[str] = []

    def dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, ())):
            st = state.get(nxt, 0)
            if st == 0:
                dfs(nxt)
            elif st == 1 and nxt in stack:
                cyc = stack[stack.index(nxt) :]
                min_idx = cyc.index(min(cyc))
                canon = tuple(cyc[min_idx:] + cyc[:min_idx])
                if canon not in seen_keys:
                    seen_keys.add(canon)
                    cycles.append(list(canon) + [canon[0]])
        stack.pop()
        state[node] = 2

    for n in sorted(graph):
        if state.get(n, 0) == 0:
            dfs(n)
    return cycles


def check_module_boundaries(root: Path, files: list[Path]) -> list[str]:
    """返回 [DEEP-IMPORT] 与 [CYCLE-DEP] 错误列表."""
    errors: list[str] = []
    graph: dict[str, set[str]] = {}
    seen_deep: set[tuple[str, str, str]] = set()

    for f in files:
        if f.suffix not in JS_EXTS | {".py"}:
            continue
        rel = f.relative_to(root)
        if "archive" in rel.parts or "tests" in rel.parts:
            continue
        src_mod = _module_of(rel.parts)
        if src_mod is None:
            continue
        graph.setdefault(src_mod, set())

        for spec, is_from_alias in _extract_imports(f):
            target = _normalize_target_parts(rel, spec)
            if not target or len(target) < 2:
                continue
            if target[0] == "modules" and len(target) >= 2:
                t_idx = 1
            elif target[0] == "src" and len(target) >= 3 and target[1] == "modules":
                t_idx = 2
            else:
                continue
            dst_mod = target[t_idx]
            if dst_mod == src_mod:
                continue
            if is_from_alias:
                cand = root.joinpath(*target)
                if not cand.is_dir() and not cand.with_suffix(".py").exists():
                    continue
            graph[src_mod].add(dst_mod)
            sub_parts = target[t_idx + 1 :]
            if sub_parts:
                first_stem = Path(sub_parts[0]).stem
                if len(sub_parts) > 1 or first_stem not in MODULE_PUBLIC_STEMS:
                    key = (rel.as_posix(), dst_mod, spec)
                    if key not in seen_deep:
                        seen_deep.add(key)
                        errors.append(
                            f"[DEEP-IMPORT] `{rel.as_posix()}` 绕过 `modules/{dst_mod}` 公开入口直接引入 `{spec}` "
                            f"-> 修复：改为从 `modules/{dst_mod}` 的公开入口（index / api / __init__）导入，或把共用逻辑下沉到 `shared/`"
                        )

    for cyc in _find_cycles(graph):
        chain = " -> ".join(cyc)
        errors.append(
            f"[CYCLE-DEP] 检测到业务域循环依赖：{chain} "
            f"-> 修复：把被双方共用的类型/契约/规则下沉到 `shared/`，或通过事件/回调打破回环"
        )
    return errors
