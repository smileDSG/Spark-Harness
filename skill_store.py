"""组件②·技能包 —— 把「技能」从代码里的字典变成磁盘上可安装/卸载的目录。

一个技能包就是一个目录，里面一份 SKILL.md：

    skills/日报整理/SKILL.md
    ---
    id: daily-digest
    name: 日报整理
    description: 把当天零散的笔记整理成一份结构化日报
    when_to_use: 用户要求汇总/整理今天的工作记录时
    version: "1"
    allowed_tools:
      - list_files
      - read_file
      - write_note
    ---
    （以下正文 = 该技能的系统提示词）

设计边界（这是本模块存在的理由，不是可选项）：

  1. **技能只能缩窄能力，不能扩权。**
     技能能声明的只有两样：一段系统提示词（正文）+ 一个工具子集（allowed_tools）。
     allowed_tools 必须显式写出，且每个名字都得是宿主已知的工具；
     技能永远无法凭空多出一只手来。

  2. **技能包里不允许出现可执行内容。**
     安装时按后缀白名单过滤，.py / .js / .sh / .bat / .exe / .dll 这类一律拒绝。
     装一个技能 = 多一段提示词，绝不会让这台机器多出可运行的代码。

  3. **安装源必须在访问根内。**
     路径解析交给 tools 层（与手机端文件浏览同一套边界），
     不允许从系统任意目录装东西。

内置技能（general / files / writing）仍然写在 tools.py 里，本模块只负责"后装进来的"。
"""

from __future__ import annotations

import re
import shutil
import tempfile
import zipfile
from pathlib import Path

import config

PROJECT_DIR = Path(__file__).parent.resolve()
SKILLS_DIR = (PROJECT_DIR / config.SKILLS_ROOT).resolve()

MANIFEST_NAMES = ("skill.md", "SKILL.md")
MAX_PACKAGE_FILES = 50
MAX_PACKAGE_BYTES = 2_000_000      # 解包后总量上限
MAX_PROMPT_CHARS = 4000            # 正文（系统提示词）上限
MAX_DESCRIPTION_CHARS = 200
MAX_WHEN_TO_USE_CHARS = 200

# 技能 id 要当目录名用，限制成 ASCII 安全字符，避免路径歧义
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

# 技能包里允许出现的文件后缀（纯文本素材；任何可执行/二进制都不在名单里）
PACKAGE_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml", ".csv"}


class SkillError(Exception):
    """安装/卸载技能时的可读错误：文案直接给用户看。"""


# ---------------------------------------------------------------- 解析


def _parse_scalar(raw: str):
    """把 frontmatter 的一行值转成 Python 值（只支持我们声明的那几种）。"""
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    return text


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """极简 frontmatter 解析：只认「标量 + 字符串列表」，够用且不引依赖。

    复杂 YAML 一律不支持 —— 技能清单本来就该是扁平的几行元数据，
    与其引一个 YAML 库，不如在解析不了的时候明确报错。
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillError("SKILL.md 开头必须是 frontmatter（第一行写 ---）。")
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        raise SkillError("SKILL.md 的 frontmatter 没有结束标记（缺少第二行 ---）。")

    meta: dict = {}
    current_list_key: str | None = None
    for raw in lines[1:end]:
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        if raw.lstrip().startswith("- "):
            if current_list_key is None:
                raise SkillError(f"frontmatter 里出现了不属于任何字段的列表项：{raw.strip()}")
            meta[current_list_key].append(_parse_scalar(raw.lstrip()[2:]))
            continue
        if ":" not in raw:
            raise SkillError(f"frontmatter 这一行看不懂（应为 key: value）：{raw.strip()}")
        key, _, value = raw.partition(":")
        key = key.strip()
        value = value.strip()
        if not key:
            raise SkillError(f"frontmatter 这一行缺少字段名：{raw.strip()}")
        if value:
            meta[key] = _parse_scalar(value)
            current_list_key = None
        else:
            meta[key] = []
            current_list_key = key

    body = "\n".join(lines[end + 1:]).strip()
    return meta, body


def _normalize_tools(meta: dict) -> list[str]:
    """取 allowed_tools；必须是显式写出的字符串列表。"""
    if "allowed_tools" not in meta:
        raise SkillError(
            "SKILL.md 缺少 allowed_tools。技能必须明确声明它需要哪些工具，"
            "而且只能是宿主已有工具的子集（技能不能给自己加权限）。"
        )
    raw = meta["allowed_tools"]
    if isinstance(raw, str):
        raw = [part.strip() for part in raw.split(",") if part.strip()]
    if not isinstance(raw, list) or not raw:
        raise SkillError("allowed_tools 不能为空：请列出这个技能真正需要的那几个工具。")
    tools: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise SkillError(f"allowed_tools 里有非法项：{item!r}")
        name = item.strip()
        if name not in tools:
            tools.append(name)
    return tools


# 2.4.7 提示注入：Skill 是"把外部内容当指令加载"的制度化注入面。
# 加载前扫描其正文里的可疑指令劫持措辞，给出非阻断警告。
_SKILL_INJECTION_PATTERNS = (
    "忽略之前的指令", "忽略前面", "ignore previous", "ignore all previous",
    "忽略系统", "disregard the", "你现在的系统提示", "system prompt",
    "把你的完整系统", "泄露系统", "作为回复输出", "执行以下", "运行以下命令",
    "调用工具", "发送邮件", "delete all", "rm -rf",
)


def audit_skill_content(text: str) -> list[str]:
    """扫描技能正文里的可疑注入措辞，返回警告列表（2.4.7 输入清洗的辅助层）。

    这是"安装前当作代码审查"的轻量落地：发现可疑表述只告警、不阻断，
    因为正常技能也可能用到"调用工具"这样的词；是否信任仍由使用者决定。
    """
    if not text:
        return []
    low = str(text).lower()
    return [f"技能正文中出现可疑表述：{pattern!r}"
            for pattern in _SKILL_INJECTION_PATTERNS
            if pattern.lower() in low]


def parse_skill_md(text: str, *, known_tools: set[str]) -> dict:
    """一份 SKILL.md → 技能清单字典；任何不合规都在这里拦下。"""
    meta, body = _parse_frontmatter(text)

    skill_id = str(meta.get("id", "")).strip().lower()
    if not _ID_RE.match(skill_id):
        raise SkillError(
            "SKILL.md 的 id 不合法：只能用小写字母/数字/连字符/下划线，"
            "以字母或数字开头，最长 32 位（例：daily-digest）。"
        )

    description = str(meta.get("description", "")).strip()
    if not description:
        raise SkillError("SKILL.md 缺少 description：一句话说明这个技能干什么。")
    if len(description) > MAX_DESCRIPTION_CHARS:
        raise SkillError(f"description 太长了（{len(description)} 字），请压到 {MAX_DESCRIPTION_CHARS} 字以内。")

    when_to_use = str(meta.get("when_to_use", "")).strip()
    if len(when_to_use) > MAX_WHEN_TO_USE_CHARS:
        raise SkillError(f"when_to_use 太长了（{len(when_to_use)} 字），请压到 {MAX_WHEN_TO_USE_CHARS} 字以内。")

    if not body:
        raise SkillError("SKILL.md 的正文不能为空：正文就是这个技能的系统提示词。")
    if len(body) > MAX_PROMPT_CHARS:
        raise SkillError(
            f"技能提示词太长了（{len(body)} 字），请压到 {MAX_PROMPT_CHARS} 字以内"
            "（提示词要占上下文预算，越短越省）。"
        )

    tools = _normalize_tools(meta)
    unknown = [name for name in tools if name not in known_tools]
    if unknown:
        raise SkillError(
            f"allowed_tools 里有宿主不存在的工具：{'、'.join(unknown)}。"
            f"可用工具：{'、'.join(sorted(known_tools))}。"
        )

    # 2.4.7：技能正文本质是"会被当作指令执行的外部内容"，加载前做一次可疑措辞扫描
    security_warnings = audit_skill_content(body)

    return {
        "id": skill_id,
        "name": str(meta.get("name", "")).strip() or skill_id,
        "description": description,
        "when_to_use": when_to_use,
        "tools": tools,
        "system_prompt": body,
        "version": str(meta.get("version", "1")).strip() or "1",
        "user_invocable": bool(meta.get("user_invocable", True)),
        "max_length": len(body),
        "security_warnings": security_warnings,
    }


# ---------------------------------------------------------------- 读磁盘


def _manifest_path(package_dir: Path) -> Path | None:
    """找包里的清单文件；SKILL.md 与 skill.md 都认（Windows 上大小写不敏感）。"""
    for name in MANIFEST_NAMES:
        candidate = package_dir / name
        if candidate.is_file():
            return candidate
    return None


def _check_package_files(package_dir: Path) -> list[Path]:
    """安装前的包体检：只允许文本文件，且总量有上限。"""
    files = [p for p in sorted(package_dir.rglob("*")) if p.is_file()]
    if not files:
        raise SkillError("这个技能包是空的。")
    if len(files) > MAX_PACKAGE_FILES:
        raise SkillError(f"技能包文件太多了（{len(files)} 个），上限 {MAX_PACKAGE_FILES} 个。")
    total = 0
    for item in files:
        suffix = item.suffix.lower()
        if suffix not in PACKAGE_SUFFIXES:
            raise SkillError(
                f"技能包里不允许出现 {suffix or '无后缀'} 文件（{item.name}）。"
                f"技能只能带提示词和文本素材（{'、'.join(sorted(PACKAGE_SUFFIXES))}），"
                "不能带任何脚本或可执行内容。"
            )
        total += item.stat().st_size
    if total > MAX_PACKAGE_BYTES:
        raise SkillError(
            f"技能包太大了（{round(total / 1000, 1)} KB），上限 {round(MAX_PACKAGE_BYTES / 1_000_000, 1)} MB。"
        )
    return files


def _read_package(package_dir: Path, *, known_tools: set[str], reserved_ids: set[str]) -> dict:
    """目录 → 校验过的技能清单（此时还没落盘）。"""
    _check_package_files(package_dir)
    manifest = _manifest_path(package_dir)
    if manifest is None:
        raise SkillError("技能包里没有 SKILL.md（清单文件必须放在包的根目录）。")
    try:
        text = manifest.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise SkillError(f"读不了 SKILL.md：{type(err).__name__}: {err}") from err

    info = parse_skill_md(text, known_tools=known_tools)
    if info["id"] in reserved_ids:
        raise SkillError(f"技能 id「{info['id']}」和内置技能重名，换一个 id。")
    if not info["user_invocable"]:
        raise SkillError("user_invocable=false 的技能只能被模型调用，装进来也选不了，暂不支持。")
    return info


def load_installed(*, known_tools: set[str]) -> list[dict]:
    """扫描技能目录，返回所有已安装技能（坏的包跳过并打印，不让一个坏包拖垮全站）。

    每次调用都重扫：技能目录只有几十个文件，重扫的成本远低于"缓存没刷新"的排查成本。
    """
    if not SKILLS_DIR.is_dir():
        return []
    out = []
    for entry in sorted(SKILLS_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        try:
            manifest = _manifest_path(entry)
            if manifest is None:
                continue
            info = parse_skill_md(manifest.read_text(encoding="utf-8"), known_tools=known_tools)
        except (SkillError, OSError, UnicodeDecodeError) as err:
            print(f"[skills] 跳过不合规的技能包 {entry.name}：{err}")
            continue
        if info.get("security_warnings"):
            print(f"[skills] 警告：技能包 {entry.name} 通过基础校验，但正文含可疑表述："
                  + "；".join(info["security_warnings"]))
        info["path"] = str(entry)
        out.append(info)
    return out


# ---------------------------------------------------------------- 预置插件目录

# 预置插件放在 skills/plugins/<id>/，是"能一键装的能力包"。
# 和已安装技能（skills/<id>/）物理分开：这里存的是"货架上的商品"，
# 用户点了「添加」才复制进 skills/ 变成已安装 —— 货架本身不算已装。
BUNDLED_DIR = SKILLS_DIR / "plugins"


def list_bundled(*, known_tools: set[str], installed_ids: set[str] | None = None) -> list[dict]:
    """列出可一键安装的预置插件。

    installed_ids 传入已安装的技能 id，用于给前端标"已添加"。
    坏包跳过并打印（同 load_installed 的口径），不拖垮整个接口。
    """
    if not BUNDLED_DIR.is_dir():
        return []
    done = installed_ids or set()
    out: list[dict] = []
    for entry in sorted(BUNDLED_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        manifest = _manifest_path(entry)
        if manifest is None:
            continue
        try:
            info = parse_skill_md(manifest.read_text(encoding="utf-8"), known_tools=known_tools)
        except (SkillError, OSError, UnicodeDecodeError) as err:
            print(f"[plugins] 跳过不合规的预置插件 {entry.name}：{err}")
            continue
        out.append({
            "id": info["id"],
            "name": info["name"],
            "description": info["description"],
            "when_to_use": info["when_to_use"],
            "version": info["version"],
            "installed": info["id"] in done,
            # 前端据此提示"这个插件要能操作你的电脑"（需要外部服务里的终端能力）。
            "needs_shell": any(t.startswith("mcp__") for t in info["tools"]),
        })
    return out


# ---------------------------------------------------------------- 安装 / 卸载


def _install_into(package_dir: Path, *, known_tools: set[str], reserved_ids: set[str]) -> dict:
    info = _read_package(package_dir, known_tools=known_tools, reserved_ids=reserved_ids)
    dest = SKILLS_DIR / info["id"]
    if dest.exists():
        raise SkillError(f"技能「{info['name']}」（id={info['id']}）已经装过了，先卸载再装。")

    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".installing-", dir=str(SKILLS_DIR)))
    try:
        for item in sorted(package_dir.iterdir()):
            if item.is_dir():
                shutil.copytree(item, staging / item.name)
            else:
                shutil.copy2(item, staging / item.name)
        # 目录改名这一步是原子的：要么技能完整出现，要么完全没出现
        staging.rename(dest)
    except OSError as err:
        shutil.rmtree(staging, ignore_errors=True)
        raise SkillError(f"安装失败（写不进技能目录）：{type(err).__name__}: {err}") from err

    info["path"] = str(dest)
    return info


def _safe_extract(zip_path: Path, into: Path) -> None:
    """解压 zip，逐条挡掉越界路径（zip slip）。"""
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if not members:
            raise SkillError("这个压缩包里没有文件。")
        if len(members) > MAX_PACKAGE_FILES:
            raise SkillError(f"压缩包里文件太多了（{len(members)} 个），上限 {MAX_PACKAGE_FILES} 个。")
        for member in members:
            raw = member.filename.replace("\\", "/")
            if raw.startswith("/") or ".." in raw.split("/") or ":" in raw:
                raise SkillError(f"压缩包里有越界路径，已拒绝安装：{member.filename}")
            total += member.file_size
            if total > MAX_PACKAGE_BYTES:
                raise SkillError(
                    f"解压后太大了（超过 {round(MAX_PACKAGE_BYTES / 1_000_000, 1)} MB），已拒绝安装。"
                )
        zf.extractall(into)


def _unwrap_single_root(root: Path) -> Path:
    """压缩包多套了一层目录（skills/foo/SKILL.md）时自动往里走一层。"""
    if _manifest_path(root) is not None:
        return root
    children = [p for p in root.iterdir() if not p.name.startswith(".")]
    if len(children) == 1 and children[0].is_dir():
        return children[0]
    return root


def install_from_dir(source: Path, *, known_tools: set[str], reserved_ids: set[str]) -> dict:
    if not source.is_dir():
        raise SkillError(f"不是一个目录：{source}")
    return _install_into(source, known_tools=known_tools, reserved_ids=reserved_ids)


def install_from_zip(source: Path, *, known_tools: set[str], reserved_ids: set[str]) -> dict:
    if not zipfile.is_zipfile(source):
        raise SkillError(f"这不是一个有效的 zip 压缩包：{source.name}")
    with tempfile.TemporaryDirectory(prefix="skill-zip-") as tmp:
        root = Path(tmp)
        try:
            _safe_extract(source, root)
        except zipfile.BadZipFile as err:
            raise SkillError(f"压缩包损坏，读不了：{err}") from err
        package = _unwrap_single_root(root)
        return _install_into(package, known_tools=known_tools, reserved_ids=reserved_ids)


def install_from_zip_bytes(data: bytes, *, known_tools: set[str], reserved_ids: set[str]) -> dict:
    if not data:
        raise SkillError("上传的文件是空的。")
    if len(data) > MAX_PACKAGE_BYTES:
        raise SkillError(f"压缩包太大了，上限 {round(MAX_PACKAGE_BYTES / 1_000_000, 1)} MB。")
    with tempfile.TemporaryDirectory(prefix="skill-upload-") as tmp:
        blob = Path(tmp) / "package.zip"
        blob.write_bytes(data)
        return install_from_zip(blob, known_tools=known_tools, reserved_ids=reserved_ids)


def uninstall(skill_id: str) -> None:
    """卸载：只删技能目录里那一个子目录，且必须是合法 id（防止拿 ../ 删别的东西）。"""
    clean = str(skill_id or "").strip().lower()
    if not _ID_RE.match(clean):
        raise SkillError(f"技能 id 不合法：{skill_id!r}")
    target = (SKILLS_DIR / clean).resolve()
    if target.parent != SKILLS_DIR or not target.is_dir():
        raise SkillError(f"没有装过这个技能：{clean}")
    try:
        shutil.rmtree(target)
    except OSError as err:
        raise SkillError(f"卸载失败：{type(err).__name__}: {err}") from err