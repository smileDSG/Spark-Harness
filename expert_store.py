"""M09 · Expert Store —— 专家定义（人设 + 启用技能 + 模型档位 + 预算）的发现与解析。

设计边界（复用技能模块的「显式目录 + 坏定义跳过 + 不引依赖」策略）：
  * 专家只在 EXPERTS_ROOT/<id>/expert.md 里；不传 expert 时回退 DEFAULT_EXPERT。
  * 专家是「能力消费者」：只能启用已有技能的 allowed_tools 并集，不能凭空加工具。
  * 单个专家解析失败只打印跳过，不拖垮启动。

专家与技能/连接器同构：都是 CapabilityRegistry 的一个视图面。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import config


class ExpertError(Exception):
    """专家定义不合法（frontmatter 缺字段、技能不存在等）。"""


EXPERTS_DIR = (Path(__file__).parent / config.EXPERTS_ROOT).resolve()
MANIFEST_NAMES = ("expert.md", "EXPERT.md")


@dataclass
class ExpertManifest:
    id: str
    name: str
    description: str
    system_prompt: str
    skills: list[str] = field(default_factory=list)
    model_url: str | None = None
    model_name: str | None = None
    max_turns: int | None = None
    budget_tokens: int | None = None
    connectors: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ frontmatter

def _parse_scalar(raw: str):
    """把 frontmatter 的一行值转成 Python 值（只支持我们声明的那几种）。"""
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    return text


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """极简 frontmatter 解析：只认「标量 + 字符串列表」，够用且不引依赖。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ExpertError("expert.md 开头必须是 frontmatter（第一行写 ---）。")
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        raise ExpertError("expert.md 的 frontmatter 没有结束标记（缺少第二行 ---）。")

    meta: dict = {}
    current_list_key: str | None = None
    for raw in lines[1:end]:
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        if raw.lstrip().startswith("- "):
            if current_list_key is None:
                raise ExpertError(f"frontmatter 里出现了不属于任何字段的列表项：{raw.strip()}")
            meta[current_list_key].append(_parse_scalar(raw.lstrip()[2:]))
            continue
        if ":" not in raw:
            raise ExpertError(f"frontmatter 这一行看不懂（应为 key: value）：{raw.strip()}")
        key, _, value = raw.partition(":")
        key = key.strip()
        value = value.strip()
        if not key:
            raise ExpertError(f"frontmatter 这一行缺少字段名：{raw.strip()}")
        if value:
            meta[key] = _parse_scalar(value)
            current_list_key = None
        else:
            meta[key] = []
            current_list_key = key

    body = "\n".join(lines[end + 1:]).strip()
    return meta, body


def _as_list(value) -> list:
    """把 frontmatter 里的列表字段归一化成 list。

    兼容两种写法：多行 `- item`（已经是 list），以及内联
    `skills: []` / `skills: a, b`（极简解析器会把内联方括号当成字符串）。
    """
    if value is None:
        return []
    if isinstance(value, list):
        return value
    text = str(value).strip()
    if text in ("[]", ""):
        return []
    # 内联逗号分隔，兜底兼容
    return [part.strip() for part in text.strip("[]").split(",") if part.strip()]


def _coerce_int(value, field_name: str, expert_id: str) -> int | None:
    if value is None:
        return None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        raise ExpertError(f"专家 {expert_id} 的 {field_name} 不是整数：{value!r}")


def parse_expert_md(text: str, *, known_skills: set[str]) -> ExpertManifest:
    """解析一份 expert.md；known_skills 用于校验启用的技能确实存在。"""
    meta, body = _parse_frontmatter(text)
    expert_id = str(meta.get("id") or "").strip()
    if not expert_id:
        raise ExpertError("expert.md 缺少 id（用作目录名，必须 ASCII 安全）。")
    name = str(meta.get("name") or expert_id).strip()
    description = str(meta.get("description") or "").strip()
    if not body:
        raise ExpertError(f"专家 {expert_id} 缺少人设正文（frontmatter 之后的内容）。")

    skills = [str(s).strip() for s in _as_list(meta.get("skills")) if str(s).strip()]
    for s in skills:
        if s not in known_skills:
            raise ExpertError(f"专家 {expert_id} 启用了未知技能：{s}（技能必须先在 /skills 存在）。")

    connectors = [str(c).strip() for c in _as_list(meta.get("connectors")) if str(c).strip()]

    return ExpertManifest(
        id=expert_id,
        name=name,
        description=description,
        system_prompt=body,
        skills=skills,
        model_url=str(meta["model_url"]).strip() or None if meta.get("model_url") else None,
        model_name=str(meta["model_name"]).strip() or None if meta.get("model_name") else None,
        max_turns=_coerce_int(meta.get("max_turns"), "max_turns", expert_id),
        budget_tokens=_coerce_int(meta.get("budget_tokens"), "budget_tokens", expert_id),
        connectors=connectors,
    )


# ------------------------------------------------------------------ 发现/加载

def _list_manifests() -> list[ExpertManifest]:
    if not EXPERTS_DIR.is_dir():
        return []
    import tools  # 延迟导入，避免与 tools 的循环依赖

    known_skills = set(tools.skill_table().keys())
    out: list[ExpertManifest] = []
    for entry in sorted(EXPERTS_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        manifest_path = None
        for name in MANIFEST_NAMES:
            candidate = entry / name
            if candidate.is_file():
                manifest_path = candidate
                break
        if manifest_path is None:
            continue
        try:
            text = manifest_path.read_text(encoding="utf-8")
            out.append(parse_expert_md(text, known_skills=known_skills))
        except ExpertError as err:
            print(f"[experts] 跳过专家 {entry.name}：{err}")
            continue
        except OSError as err:
            print(f"[experts] 跳过专家 {entry.name}：读文件失败 {err}")
            continue
    return out


def load_installed() -> list[ExpertManifest]:
    """扫描 EXPERTS_ROOT，返回所有合法专家（坏定义跳过）。"""
    return _list_manifests()


def load_one(expert_id: str) -> ExpertManifest | None:
    """按 id 取单个专家；不存在返回 None。"""
    for m in _list_manifests():
        if m.id == expert_id:
            return m
    return None


def resolve_expert(expert_id: str | None = None) -> ExpertManifest | None:
    """把 expert id 解析成 manifest；id 为 None 时用 DEFAULT_EXPERT。

    返回 None 表示「没有可用专家」——调用方应回退到模块级默认人设。
    """
    target = expert_id or config.DEFAULT_EXPERT
    return load_one(target)


def get_experts() -> list[dict]:
    """给前端 /experts 用的精简清单。"""
    out: list[dict] = []
    for m in load_installed():
        out.append({
            "id": m.id,
            "name": m.name,
            "description": m.description,
            "skills": m.skills,
            "model_name": m.model_name,
            "max_turns": m.max_turns,
        })
    return out
