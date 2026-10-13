"""组件② 工具注册表 —— 工具的"花名册"。

一本花名册干两件事：
  1. 往外（给模型）：get_tool_specs() 交出处方说明书，让模型知道有哪些手可用
  2. 往内（给程序）：run_tool(名字, 参数) 执行模型点名的那只手

给业务代码的用法只有这两个函数，别的都是内部细节。

------------------------------------------------------------------
这一版的关键升级：从"成品工具"变成"积木工具"
------------------------------------------------------------------
原来的四个工具是业务级的：列出目录 / 读文件 / 搜关键词 / 新建笔记。
它们只能干"已经想到的那几件事"——比如用户说"把第二行的时间改成今天"，
write_note 只会新建、不许覆盖，所以这件事当时**根本做不到**。

现在补上三个原语级的：
    glob_files    按模式找文件（不记得文件名时用）
    edit_file     精确替换某段文字 ← 这一条才让"改笔记"这件事成立
    append_file   往文件末尾追加（比整篇重写安全）

比喻：原来给模型的是"一台只能煮饭的电饭煲"，现在给的是"刀、火、锅"。

设计取舍：**工具数量要克制。**
多一个功能重叠的工具（比如再开一个 grep 和 search_files 并排），
小模型就会在两个像的工具之间反复纠结、选错。
所以"正则搜索"没做成新工具，而是在 search_files 上加了 regex 参数。
现在共 7 个工具，工具说明书约占 1000 字上下文，这是要付的成本。
"""

import fnmatch
import hashlib
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path

import config
import model_client
import rag
import skill_store
import python_runtime

# ---------- 安全底线：硬规矩写在这里，模型说什么都不能越 ----------

PROJECT_DIR = Path(__file__).parent.resolve()
NOTES_ROOT = (PROJECT_DIR / config.NOTES_ROOT).resolve()

# 访问根：手机端能浏览/读/下载/上传的范围，可配多个（见 config.ACCESS_ROOTS）。
# 未配置则退回笔记根，与旧版一致。手机上看到的"虚拟根"就是这组根的列表。
ACCESS_ROOTS = config.ACCESS_ROOTS or [NOTES_ROOT]
# 工作根：Agent 每次运行绑定自己的目录；CLI 和旧调用默认仍使用笔记根。
WORK_DIR = NOTES_ROOT
_RUN_WORK_DIR: ContextVar[Path | None] = ContextVar("spark_run_work_dir", default=None)


def get_work_dir() -> Path:
    """Return this run's work root, falling back to the legacy process default."""
    return _RUN_WORK_DIR.get() or WORK_DIR


@contextmanager
def use_work_dir(path):
    """Bind a validated work root to the current execution context."""
    root = Path(path).resolve()
    if not root.is_dir() or not (
        root == NOTES_ROOT
        or any(root == allowed or allowed in root.parents for allowed in ACCESS_ROOTS)
    ):
        raise ToolError("工作目录不存在或不在允许访问范围内。")
    token = _RUN_WORK_DIR.set(root)
    try:
        yield root
    finally:
        _RUN_WORK_DIR.reset(token)

ALLOWED_SUFFIXES = {
    ".md", ".txt", ".py", ".json", ".csv", ".log",            # 原有文本
    ".html", ".css", ".js", ".ts", ".tsx", ".vue",            # Web / 代码类（移动端 MVP）
}
MAX_FILE_BYTES = 1_000_000   # 单个文件超过 1MB 直接拒绝
MAX_READ_LINES = 200         # 单次最多读 200 行，防止撑爆上下文
MAX_SEARCH_HITS = 50         # 搜索最多扫出的命中条数上限
MAX_GLOB_HITS = 50           # 按模式找文件最多返回多少个


class ToolError(Exception):
    """工具层统一抛出的错误。message 是给模型/人看的中文说明。"""


# ---------- 路径安全检查（整个工具层最容易写错的一处） ----------


def _normalize_rel(raw_path):
    """把模型给的路径统一成"相对笔记根目录"的写法。

    模型经常会把根目录名也写进去（写成 notes/计划.md），
    但笔记根目录本身就是 notes，所以要把它去掉，
    否则会变成 notes/notes/计划.md 这种找不到的路径。
    """
    text = str(raw_path).strip().replace("\\", "/")
    root_name = get_work_dir().name
    if text == root_name:
        return ""
    if text.startswith(root_name + "/"):
        return text[len(root_name) + 1:]
    return text


def _safe_path(raw_path, must_exist=True):
    """把模型给的路径规范化，再确认它没有跑到笔记目录外面去。

    关键点：先拼接、再 resolve()（把 ../ 全部展开），最后才判断是否越界。
    如果先判断字符串开头，就会被 "notes/../../../Windows" 这类路径绕过。
    """
    if raw_path is None or not str(raw_path).strip():
        raise ToolError("缺少 path 参数：请提供文件路径，例如 计划.md")

    work_dir = get_work_dir()
    candidate = (work_dir / _normalize_rel(raw_path)).resolve()

    # 判断是否在允许目录内：要么就是根目录本身，要么根目录是它的上级之一
    if candidate != work_dir and work_dir not in candidate.parents:
        raise ToolError(
            f"路径超出允许范围。只能访问 {work_dir} 目录内的文件，请换一个路径。{_boundary_hint(raw_path)}"
        )

    if candidate.suffix.lower() not in ALLOWED_SUFFIXES:
        allowed = "、".join(sorted(ALLOWED_SUFFIXES))
        raise ToolError(f"只能读写文本文件（{allowed}），这个文件类型不允许访问。")

    if must_exist and not candidate.is_file():
        raise ToolError(f"文件不存在：{candidate.name}。可以先用 list_files 看看有哪些文件。")

    if must_exist and candidate.stat().st_size > MAX_FILE_BYTES:
        size_kb = round(candidate.stat().st_size / 1000, 1)
        limit_mb = round(MAX_FILE_BYTES / 1_000_000, 2)
        raise ToolError(f"文件太大（{size_kb} KB），超过 {limit_mb} MB 上限，请换一个更小的文件。")

    return candidate


def _boundary_hint(raw_path) -> str:
    """越权拒绝时给模型一条出路：T9 实测病根是它把 workspace/… 写成了绝对路径
    /workspace，被拦后不知道"相对工作区路径才是对的"，只好拿 subprocess 绕路。
    只在工作区一层内找（根下文件、或某个子目录里的同名文件），找到就报相对路径。"""
    text = str(raw_path or "").replace("\\", "/").strip()
    tail = text.rstrip("/").rsplit("/", 1)[-1] if "/" in text or ":" in text else text
    if not tail or "/" in tail:
        return ""
    work_dir = get_work_dir()
    try:
        for child in work_dir.iterdir():
            if child.name == tail:
                return f" 提示：工作区里有 {child.relative_to(work_dir).as_posix()}，用这个相对路径即可（不要带盘符或开头的 /）。"
            if child.is_dir():
                inner = child / tail
                if inner.exists():
                    return f" 提示：工作区里有 {inner.relative_to(work_dir).as_posix()}，用这个相对路径即可（不要带盘符或开头的 /）。"
    except OSError:
        return ""
    return ""


def _safe_dir(raw_dir):
    """同样检查，只不过这次要的是一个目录。"""
    text = _normalize_rel(raw_dir) if raw_dir else ""
    work_dir = get_work_dir()
    candidate = (work_dir / text).resolve()
    if candidate != work_dir and work_dir not in candidate.parents:
        raise ToolError(f"目录超出允许范围。只能访问 {work_dir} 内的目录。{_boundary_hint(raw_dir)}")
    if not candidate.is_dir():
        raise ToolError(f"目录不存在：{text or '.'}。")
    return candidate


# ---------- 访问根（手机端浏览/读/下载/上传用；与 agent 工作根解耦） ----------
#
# 手机端看到的路径是"虚拟根 + 根内相对路径"的写法，例如：
#     ""                        → 虚拟根（列出所有可访问的根）
#     "E:"                      → E 盘根目录
#     "E:/workbuddy/my-project" → E 盘里的某个项目
# 第一段是"根的名字"（盘符根给 E:，普通目录给目录名），后面是根内相对路径。
# 好处：路径本身自带"属于哪个根"，后端不需要额外状态就能还原成绝对路径。

def _root_token(root: Path) -> str:
    """根在虚拟根里的显示名：Windows 盘符根给 'E:'，普通目录给它的目录名。"""
    if root.parent == root:          # 盘符根（E:\ 的上级还是自己）
        return root.drive or root.name
    return root.name


def _split_access_rel(rel) -> tuple[str, str]:
    """把 "E:/a/b" 拆成 ("E:", "a/b")；"E:" 拆成 ("E:", "")。"""
    text = str(rel or "").strip().replace("\\", "/").strip("/")
    head, _, rest = text.partition("/")
    return head, rest


def _find_root(token: str):
    """按名字找根；盘符大小写不敏感。找不到返回 None。"""
    for root in ACCESS_ROOTS:
        name = _root_token(root)
        if name == token or name.lower() == token.lower():
            return root
    return None


def _within_access(candidate: Path) -> bool:
    """候选路径是否落在任一访问根内（含根本身）。"""
    return any(candidate == r or r in candidate.parents for r in ACCESS_ROOTS)


def access_root_entries():
    """虚拟根的内容：把每个可访问的根列成一条目录项。"""
    out = []
    for root in ACCESS_ROOTS:
        if not root.is_dir():
            continue
        token = _root_token(root)
        out.append({
            "name": token,
            "path": token,
            "type": "dir",
            "size": None,
            "mtime": int(root.stat().st_mtime),
        })
    return out


def access_rel(target: Path) -> str:
    """绝对路径 → 手机端写法（access 的反向操作）。"""
    for root in ACCESS_ROOTS:
        if target == root:
            return _root_token(root)
        if root in target.parents:
            return f"{_root_token(root)}/{target.relative_to(root).as_posix()}"
    return str(target)


def _access_dir(raw_dir):
    """列目录用：还原到某个访问根下并校验越界。虚拟根（空串）由调用方另行处理。"""
    head, rest = _split_access_rel(raw_dir)
    if not head:
        raise ToolError("虚拟根不是真实目录，请先选择一个盘或目录。")
    root = _find_root(head)
    if root is None:
        raise ToolError(f"未知的根：{head}。可访问的根有：" +
                        "、".join(_root_token(r) for r in ACCESS_ROOTS))
    candidate = (root / rest).resolve()
    if not _within_access(candidate):
        raise ToolError(f"目录超出允许范围。只能访问 {head} 内的目录。")
    if not candidate.is_dir():
        raise ToolError(f"目录不存在：{rest or head}。")
    return candidate


def _access_path(raw_path, must_exist=True):
    """读/下载用：还原到访问根下、套白名单与大小校验（与 _safe_path 同构）。"""
    if raw_path is None or not str(raw_path).strip():
        raise ToolError("缺少 path 参数：请提供文件路径。")
    head, rest = _split_access_rel(raw_path)
    root = _find_root(head)
    if root is None or not rest:
        raise ToolError(f"路径不完整：请给出「根/文件」，例如 E:/项目/说明.md")
    candidate = (root / rest).resolve()
    if not _within_access(candidate):
        raise ToolError(f"路径超出允许范围。只能访问 {head} 内的文件。")
    if candidate.suffix.lower() not in ALLOWED_SUFFIXES:
        allowed = "、".join(sorted(ALLOWED_SUFFIXES))
        raise ToolError(f"只能读写文本文件（{allowed}），这个文件类型不允许访问。")
    if must_exist and not candidate.is_file():
        raise ToolError(f"文件不存在：{candidate.name}。")
    if must_exist and candidate.stat().st_size > MAX_FILE_BYTES:
        raise ToolError(
            f"文件太大（{round(candidate.stat().st_size / 1000, 1)} KB），"
            f"超过 {round(MAX_FILE_BYTES / 1_000_000, 2)} MB 上限。"
        )
    return candidate


def _work_root_label() -> str:
    """工作根的人类可读标签（供前端展示）。"""
    return access_rel(get_work_dir())


def set_work_root(rel_dir=""):
    """把 agent 的工作根切到某个访问根内的目录；空串=还原默认笔记根。

    只允许切到访问根**内部**（不能直接等于某个根），避免一放开就是整个盘。
    返回工作根标签供前端展示。
    """
    global WORK_DIR
    if not str(rel_dir or "").strip():
        WORK_DIR = NOTES_ROOT
        return _work_root_label()
    target = _access_dir(rel_dir)
    if any(target == r for r in ACCESS_ROOTS):
        raise ToolError("不能把整个盘设为工作目录，请往下选一个具体的项目目录。")
    WORK_DIR = target
    return _work_root_label()


def get_work_root_str():
    """当前工作根标签（给前端初始态展示）。"""
    return _work_root_label()


def _write_text(file_path, content):
    """统一的写入口，把"写不进去"翻译成人能看懂的话。

    本机有个坑：文件建好几分钟后，安全软件会把它锁住，
    这时覆盖写会抛 PermissionError。这种错必须说清楚，
    否则模型会以为是路径问题，傻乎乎地换路径重试。
    """
    try:
        file_path.write_text(content, encoding="utf-8")
    except PermissionError:
        raise ToolError(
            f"写不进去：{file_path.name} 被系统锁住了（本机安全软件会锁住已存在的文件）。"
            f"建议改用一个新的文件名保存。"
        )
    except OSError as err:
        raise ToolError(f"写入失败：{type(err).__name__}: {err}")


def _clip(text, limit=30):
    """把一段文字压成一行短提示，方便塞进错误信息里。"""
    one_line = " ".join(str(text).split())
    return one_line if len(one_line) <= limit else one_line[:limit] + "…"


def _human_size(num_bytes):
    """列表容量给人看：小文件用字节展示。

    统一用 KB 会让 24 字节显示成 "0.0 KB"，模型会把这当成"文件是空的"
    并据此答错（2026-10-04 v2 审计：4 条失败源于此），所以 KB 以下用字节。
    """
    size = int(num_bytes)
    if size < 1000:
        return f"{size} B"
    if size < 1000 * 1000:
        return f"{round(size / 1000, 1)} KB"
    return f"{round(size / (1000 * 1000), 1)} MB"


# ---------- 读类工具 ----------


def tool_list_files(dir=""):
    """看看目录里有哪些文件（只看这一层，不往里钻）。"""
    work_dir = get_work_dir()
    target = _safe_dir(dir)
    entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    if not entries:
        return f"目录 {target.relative_to(work_dir) or '.'} 是空的。"

    lines = [f"目录 {(target.relative_to(work_dir))!s} 下共有 {len(entries)} 项："]
    for item in entries:
        rel = item.relative_to(work_dir)
        if item.is_dir():
            lines.append(f"  [文件夹] {rel}/")
        else:
            lines.append(f"  [文件]   {rel}  ({_human_size(item.stat().st_size)})")
    return "\n".join(lines)


def tool_read_file(path, max_lines=MAX_READ_LINES):
    """读某个笔记的正文。超出上限就截断，并明确告诉调用方"被截断了"。"""
    file_path = _safe_path(path)
    try:
        max_lines = int(max_lines)
    except (TypeError, ValueError):
        raise ToolError("max_lines 必须是数字，例如 100。")

    text = file_path.read_text(encoding="utf-8", errors="replace")
    all_lines = text.splitlines()
    shown = all_lines[:max_lines]

    body = "\n".join(shown)
    if len(all_lines) > max_lines:
        body += (
            f"\n\n[注意：内容已被截断，以上只是前 {max_lines} 行，"
            f"全文共 {len(all_lines)} 行]"
        )
    return f"文件 {file_path.relative_to(get_work_dir())} 的内容：\n\n{body}"


def tool_glob_files(pattern="*.md", dir=""):
    """按文件名模式找文件（支持 * 和 **）。

    list_files 是"看这个文件夹里有什么"，glob_files 是"全目录找像这样的文件"。
    """
    target = _safe_dir(dir)
    pattern = str(pattern or "*").strip() or "*"

    # 模式本身也要防越界：不允许出现 .. 或盘符
    if ".." in pattern or ":" in pattern or pattern.startswith(("/", "\\")):
        raise ToolError("模式里不允许出现 .. / 盘符 / 开头的斜杠，只能写相对模式，例如 **/*.md。")

    hits = []
    truncated = False
    for item in sorted(target.glob(pattern)):
        if not item.is_file() or item.suffix.lower() not in ALLOWED_SUFFIXES:
            continue
        if len(hits) >= MAX_GLOB_HITS:
            truncated = True
            break
        hits.append((item.relative_to(get_work_dir()), item.stat().st_size))

    if not hits:
        return (f"没有找到匹配「{pattern}」的文件。"
                f"可以先调 list_files 看看目录里到底有什么。")

    lines = [f"匹配「{pattern}」的文件共 {len(hits)} 个："]
    lines += [f"  {rel}  ({_human_size(size)})" for rel, size in hits]
    if truncated:
        lines.append(f"（还有更多未显示，最多只列 {MAX_GLOB_HITS} 个）")
    return "\n".join(lines)


def tool_search_files(keyword, max_results=10, dir="", regex=False):
    """在笔记里搜内容。默认按原样文字搜；regex=true 时按正则搜。

    正则能搜"任意数字"这类模糊模式，但也容易写错，
    写错时错误提示要教它怎么退回去用普通搜索。
    """
    if not keyword or not str(keyword).strip():
        raise ToolError("缺少 keyword 参数：请提供要搜索的内容。")
    try:
        max_results = int(max_results)
    except (TypeError, ValueError):
        raise ToolError("max_results 必须是数字，例如 10。")

    keyword = str(keyword).strip()
    is_regex = str(regex).strip().lower() in ("true", "1", "yes")

    if is_regex:
        try:
            compiled = re.compile(keyword)
        except re.error as err:
            raise ToolError(
                f"正则表达式写错了（{err}）。如果只是想搜原样的文字，"
                f"把 regex 设成 false；想搜 . * + ? ( ) [ ] 这些符号本身，"
                f"要在它前面加一个反斜杠。"
            )
        matcher = lambda line: compiled.search(line) is not None      # noqa: E731
        label = f"正则「{keyword}」"
    else:
        matcher = lambda line: keyword in line                         # noqa: E731
        label = f"关键词「{keyword}」"

    target = _safe_dir(dir)
    hits = []
    scanned = 0

    for file_path in sorted(target.rglob("*")):
        if not file_path.is_file() or file_path.suffix.lower() not in ALLOWED_SUFFIXES:
            continue
        scanned += 1
        try:
            content = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line_no, line in enumerate(content.splitlines(), start=1):
            if matcher(line):
                rel = file_path.relative_to(get_work_dir())
                hits.append(f"{rel} 第 {line_no} 行：{line.strip()}")
                if len(hits) >= MAX_SEARCH_HITS:
                    break
        if len(hits) >= MAX_SEARCH_HITS:
            break

    if not hits:
        return f"没有找到包含{label}的内容（共扫描 {scanned} 个文件）。"

    shown = hits[:max_results]
    result = f"{label}共命中 {len(hits)} 处，显示前 {len(shown)} 处：\n" + "\n".join(
        f"  {h}" for h in shown
    )
    if len(hits) > max_results:
        result += f"\n（还有 {len(hits) - max_results} 处未显示，可调大 max_results）"
    return result


_QUERY_REWRITE_PROMPT = (
    "把下面的用户问题改写成适合关键词检索的短查询：只保留 2~6 个核心词，"
    "用空格分隔，去掉疑问词、代词和客套话。只输出短查询本身。\n"
    "用户问题：{q}"
)


def _rewrite_query(q):
    """P3 改写器：本地主模型一次性归一。失败返回空串，service 层自动退回单路。"""
    if not getattr(config, "RAG_QUERY_REWRITE", True):
        return ""
    try:
        out = model_client.chat(
            [{"role": "user", "content": _QUERY_REWRITE_PROMPT.format(q=q)}]
        )
    except Exception:
        return ""
    return (out.get("text") or "").strip().splitlines()[0][:60] if out.get("text") else ""


def tool_rag_search(query, max_results=6):
    """在本地笔记知识库里做词面+n-gram 的 BM25 检索，返回带出处（文件名+行号）的片段。

    与 search_files 的区别：search_files 是逐行字面扫描（必须原词命中）；
    rag_search 走索引并按 IDF×词频×长度归一打分，同义改写的中文短问句更容易召回，
    且每个片段标 [C#] 出处便于引用。注意它是词法检索，不是语义向量检索：
    与笔记完全不共享字面的问法会搜不到。
    """
    if query is None or not str(query).strip():
        raise ToolError("缺少 query 参数：请描述你想找的内容，例如 怎么插入图片。")
    try:
        top_k = int(max_results)
    except (TypeError, ValueError):
        top_k = 6
    result = rag.get_default_service().build_context(
        str(query), top_k=top_k, max_chars=3000, rewrite=_rewrite_query)
    if not result:
        return ("没有在笔记库里找到足以支撑回答的内容（已按 BM25 词面检索并做了可信度判断，"
                "低于阈值的命中不予采用）。可以换个更接近笔记用词的说法，或用 search_files 按关键词搜索。")
    # 实测（T10 真模型 9/9 选中）：素材里的 [C1] 标记进了模型视野，但回答 0/9 带引用，
    # 全靠裸文本转述。指令放尾部 0/3 无效（4B 模型对长结果末尾的指令跟随弱），
    # 移到素材开头再测。
    return ("（要求：回答中引用以下素材时在句末标注编号，如 ……见 [C1]；"
            "素材里没有的内容不要标。）\n\n" + result["packed"])


def tool_run_python(script_path=None, code=None, timeout_seconds=30, args=None):
    """在受限制的工作区内运行一段 Python 脚本（端侧执行边界 + 人工审批）。

    这是 Wave 4 的执行闭环：模型可以生成并运行脚本（T8 写脚本统计、T9 修脚本重跑），
    但所有执行都被锁在 WORK_DIR 内、有超时与输出上限、走审批（strict 下 ask）。
    运行结果（含 stderr）会回喂给模型，支持「报错 -> 修复 -> 重跑」。

    与 shell/系统命令的区别：这里只跑 Python，且路径、超时、输出、环境都被宿主边界锁死，
    不是开放的系统 shell。
    """
    if not script_path and not code:
        raise ToolError("缺少 script_path 或 code：请告诉我运行哪个脚本，或直接给出要执行的代码。")
    try:
        timeout = int(timeout_seconds) if timeout_seconds else 30
    except (TypeError, ValueError):
        timeout = 30
    if timeout <= 0 or timeout > 300:
        timeout = 30

    work = get_work_dir().resolve()
    if code:
        # 内联代码：落到 workspace 内一个带时间戳的脚本，可审计、可重跑。
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = work / f"_run_python_{ts}.py"
        target.write_text(str(code), encoding="utf-8")
    else:
        target = Path(str(script_path))
        if not target.is_absolute():
            target = work / target
        target = target.resolve()
        # 入口路径限制：脚本必须在 WORK_DIR 内（run_python 内部还会再校验一次）。
        try:
            target.relative_to(work)
        except ValueError:
            raise ToolError("脚本路径不在允许的工作区内，已拒绝执行。")
        if not target.is_file():
            raise ToolError(f"找不到脚本文件：{script_path}")

    argv = [str(target)]
    if args:
        argv.extend(str(a) for a in (args if isinstance(args, (list, tuple)) else [args]))
    result = python_runtime.run_python(
        argv,
        cwd=work,
        limits=python_runtime.RunLimits(workspace_root=work, timeout_seconds=timeout),
    )
    return result.to_text()


# ---------- 写类工具 ----------


def _looks_like_python(content) -> bool:
    """内容一眼就是 .py 源码（import/def 顶格写）——T8 实测模型拿 write_note
    存脚本，落成一个 .md 假脚本，workspace 里永远生不出真文件。"""
    if content is None:
        return False
    first = [ln for ln in str(content).splitlines() if ln.strip()][:6]
    return bool(first) and any(ln.startswith(("import ", "from ", "def ", "#!/")) for ln in first)


def tool_write_note(title, content):
    """新建一条笔记。故意不允许覆盖同名文件，避免把已有内容冲掉。"""
    if not title or not str(title).strip():
        raise ToolError("缺少 title 参数：请提供笔记标题。")
    if content is None or not str(content).strip():
        raise ToolError("缺少 content 参数：请提供笔记正文。")
    if _looks_like_python(content):
        raise ToolError(
            "这看起来是 Python 脚本源码，不该存成笔记（会变成 .md 假脚本）。"
            "请用 append_file 写到 workspace/ 下（如 path=workspace/字数统计.py，"
            "文件不存在时它就是新建），再用 run_python 运行它。"
        )

    safe_name = re.sub(r'[\\/:*?"<>|]', "_", str(title).strip())
    work_dir = get_work_dir()
    file_path = (work_dir / f"{safe_name}.md").resolve()
    if work_dir not in file_path.parents:
        raise ToolError("文件名不合法，请换一个标题。")
    if file_path.exists():
        raise ToolError(
            f"已存在同名笔记《{safe_name}》。想改它的内容请用 edit_file（改某几行）"
            f"或 append_file（在末尾追加）；想另存一份请换一个标题。"
        )

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    _write_text(file_path, f"# {safe_name}\n\n> 创建时间：{stamp}\n\n{content}\n")
    return f"已新建笔记：{file_path.relative_to(work_dir)}"


def tool_append_file(path, content):
    """往文件末尾追加内容。文件不存在就直接建一个。"""
    if content is None or not str(content).strip():
        raise ToolError("缺少 content 参数：请提供要追加的内容。")

    file_path = _safe_path(path, must_exist=False)
    existed = file_path.is_file()

    if existed:
        old = file_path.read_text(encoding="utf-8", errors="replace")
        body = old.rstrip("\n") + "\n\n" + str(content).rstrip() + "\n"
    else:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        body = str(content).rstrip() + "\n"

    _write_text(file_path, body)
    action = "追加到" if existed else "新建并写入"
    return f"已{action}：{file_path.relative_to(get_work_dir())}"


def tool_edit_file(path, old_text, new_text):
    """把文件里的某段文字精确替换成新内容。**这是让"改笔记"成立的那个工具。**

    三条硬检查（顺序不能变），每一条都对应模型的一种典型失误：

      1. old_text 找不到 → 它记错了原文。提示它先 read_file，别瞎猜。
      2. old_text 出现多次 → 它给的上下文不够，不知道改哪一处。
         拒绝执行并要求多带几行上下文 —— 这是最关键的一条：
         宁可让它重试一次，也不能改错位置（改错了用户根本不知道）。
      3. old_text 和 new_text 一样 → 它在做无用功，直接告诉它没必要改。
    """
    if not old_text or not str(old_text).strip():
        raise ToolError("缺少 old_text 参数：请提供要被替换掉的原文字。")
    if new_text is None:
        raise ToolError("缺少 new_text 参数：请提供替换成的新内容（想删掉就填空字符串）。")
    if str(old_text) == str(new_text):
        raise ToolError("old_text 和 new_text 一模一样，没有需要修改的内容。")

    file_path = _safe_path(path)
    text = file_path.read_text(encoding="utf-8", errors="replace")

    count = text.count(str(old_text))
    if count == 0:
        raise ToolError(
            f"在 {file_path.relative_to(get_work_dir())} 里找不到这段原文（{_clip(old_text)}）。"
            f"请先用 read_file 看清原文再改，注意标点和空格要完全一致。"
        )
    if count > 1:
        raise ToolError(
            f"这段原文在文件里出现了 {count} 次，无法确定要改哪一处。"
            f"请在 old_text 里多带一点上下文（比如连它前面一行的标题一起写上）让它唯一。"
        )

    new_content = text.replace(str(old_text), str(new_text), 1)
    _write_text(file_path, new_content)

    delta = len(new_content) - len(text)
    sign = "+" if delta >= 0 else ""
    return (f"已修改 {file_path.relative_to(get_work_dir())}："
            f"把「{_clip(old_text)}」改成「{_clip(new_text)}」（{sign}{delta} 字符）")


def file_effect(name, args, work_root):
    """Verify a completed write using the file, not the tool's prose output."""
    if name not in {"write_note", "edit_file", "append_file"}:
        return None
    root = Path(work_root).resolve()
    if root != get_work_dir().resolve():
        return None
    if name == "write_note":
        title = str(args.get("title") or "").strip()
        if not title:
            return None
        relative = re.sub(r'[\\/:*?"<>|]', "_", title) + ".md"
    else:
        relative = _normalize_rel(args.get("path") or "")
    path = (root / relative).resolve()
    if root not in path.parents or path.suffix.lower() not in ALLOWED_SUFFIXES:
        return None
    try:
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None
    return {
        "operation": name,
        "relative_path": path.relative_to(root).as_posix(),
        "work_root": root.as_posix().casefold(),
        "sha256": digest,
    }


# ---------- 花名册：说明书 + 对应的执行函数 ----------
#
# 写说明书的规矩：
#   写"什么时候用它"，不写"它是什么"——模型需要的是决策依据，不是名词解释
#   必填参数给例子，选填参数给默认值
#   容易搞混的两个工具，要在描述里直接点明区别（比如 list_files 和 glob_files）

REGISTRY = {
    "list_files": {
        "spec": {
            "name": "list_files",
            "description": (
                "看某个目录里有哪些文件和文件夹（只看这一层）。"
                "当你想知道「这个目录下有什么」、或不确定文件叫什么时使用。"
                "如果要跨目录按文件名模式找，用 glob_files。"
            ),
            "parameters": {
                "dir": {"type": "string",
                        "description": "要查看的子目录（选填），不填表示根目录"},
            },
            "required": [],
        },
        "func": tool_list_files,
    },
    "read_file": {
        "spec": {
            "name": "read_file",
            "description": (
                "读取某份笔记的文字内容。想看某份笔记写了什么、"
                "或改文件前先确认原文时使用。"
            ),
            "parameters": {
                "path": {"type": "string",
                         "description": "文件路径（必填），相对笔记目录，例如 计划.md"},
                "max_lines": {"type": "integer",
                              "description": "最多读多少行（选填），默认 200"},
            },
            "required": ["path"],
        },
        "func": tool_read_file,
    },
    "glob_files": {
        "spec": {
            "name": "glob_files",
            "description": (
                "按文件名模式跨目录找文件，支持 * 和 **，例如 **/*.md、计划*、**/2026*.md。"
                "当用户记不清文件名、或想找某一类文件时使用。"
                "只看单个目录里有什么请用 list_files。"
            ),
            "parameters": {
                "pattern": {"type": "string",
                            "description": "文件名模式（必填），例如 **/*.md"},
                "dir": {"type": "string",
                        "description": "在哪个子目录里找（选填），不填表示全部"},
            },
            "required": ["pattern"],
        },
        "func": tool_glob_files,
    },
    "search_files": {
        "spec": {
            "name": "search_files",
            "description": (
                "在所有笔记里搜内容，返回命中的文件和行号。"
                "当用户记不清哪份笔记写过某个内容时使用。"
                "默认按原样文字搜；要找「任意数字」这类模糊模式时把 regex 设为 true。"
            ),
            "parameters": {
                "keyword": {"type": "string",
                            "description": "要搜的内容（必填）"},
                "regex": {"type": "boolean",
                          "description": "是否按正则搜（选填），默认 false 即普通文字搜索"},
                "max_results": {"type": "integer",
                                "description": "最多返回几条（选填），默认 10"},
                "dir": {"type": "string",
                        "description": "在哪个子目录里搜（选填），不填表示全部"},
            },
            "required": ["keyword"],
        },
        "func": tool_search_files,
    },
    "rag_search": {
        "spec": {
            "name": "rag_search",
            "description": (
                # 「什么时候用」必须写在首句：TOOL_SPEC_SLIM=true 时宿主只取描述的第一句
                # （Phase 104 为省 token 定的默认）。原来把使用时机放在第二句，精简后模型
                # 只看到"做 BM25 词面检索"，与 search_files 无从区分——实测 434 条运行轨迹里
                # 这个工具被选中 0 次，而 read_file 被选了 2371 次。
                "要翻笔记找答案时先用它：按问题在本地笔记库里做 BM25 检索，"
                "返回带出处（文件名+行号）的片段。"
                "适合「这件事笔记里怎么写的」「有没有讲过 XX」这类提问；普通闲聊不要用。"
            ),
            "parameters": {
                # 要短关键词是有实测依据的：拒答门看 top1 置信度（命中词占 query
                # IDF 质量的比例），query 越长虚词越多、置信度被稀释得越狠——
                # 同一主题「工具说明 模型 挑错工具」conf=0.225 稳过，
                # 45 字对话腔长句 conf=0.041 被拒（门=0.062）。plan 模式曾因
                # 整句 query 次次被拒，把 token 预算全烧在无效重试上。
                "query": {"type": "string",
                          "description": "要找的内容，用 2~6 个关键词（必填），"
                                         "例如 工具说明 挑错工具；不要写整句话，"
                                         "长句会稀释检索置信度导致被判为库里没有"},
                "max_results": {"type": "integer",
                                "description": "最多返回几条（选填），默认 6"},
            },
            "required": ["query"],
        },
        "func": tool_rag_search,
    },
    "write_note": {
        "spec": {
            "name": "write_note",
            "description": (
                "新建一条全新的笔记。只在用户明确要求「记一条新笔记」时使用。"
                "同名笔记不会被覆盖；想改已有笔记的内容请用 edit_file。"
            ),
            "parameters": {
                "title": {"type": "string", "description": "笔记标题（必填），同时作为文件名"},
                "content": {"type": "string", "description": "笔记正文（必填），支持 Markdown"},
            },
            "required": ["title", "content"],
        },
        "func": tool_write_note,
    },
    "edit_file": {
        "spec": {
            "name": "edit_file",
            "description": (
                "把已有笔记里的某段文字替换成新内容。"
                "当用户要求「改一下」「把某句换成」「更新某个信息」时使用。"
                "old_text 必须是文件里原样存在的文字，且要唯一（不够唯一就多带几行上下文）。"
            ),
            "parameters": {
                "path": {"type": "string", "description": "文件路径（必填），例如 计划.md"},
                "old_text": {"type": "string",
                             "description": "要被替换掉的原文字（必填），必须与文件里完全一致"},
                "new_text": {"type": "string",
                             "description": "替换成的新内容（必填），想删掉就填空字符串"},
            },
            "required": ["path", "old_text", "new_text"],
        },
        "func": tool_edit_file,
    },
    "append_file": {
        "spec": {
            "name": "append_file",
            "description": (
                "在已有笔记的末尾追加内容，不覆盖原有内容。"
                "当用户要求「补一条」「追加」「加上今天的情况」时使用。"
                "文件不存在会自动新建。"
            ),
            "parameters": {
                "path": {"type": "string", "description": "文件路径（必填），例如 日志.md"},
                "content": {"type": "string", "description": "要追加的内容（必填）"},
            },
            "required": ["path", "content"],
        },
        "func": tool_append_file,
    },
    "run_python": {
        "spec": {
            "name": "run_python",
            "description": (
                "在工作区内运行一段 Python 脚本，返回 stdout/stderr/退出码/是否超时。"
                "用于「写个脚本统计/处理文件」「运行脚本并报告结果」「脚本报错就修好再跑」这类闭环任务。"
                "只能在 WORK_DIR 内运行、有超时与输出上限；strict 模式下需要你确认后才执行。"
                "不要用来执行系统命令或访问工作区外的文件。"
            ),
            "parameters": {
                "script_path": {"type": "string",
                               "description": "要运行的脚本路径（相对 WORK_DIR 或绝对且在 WORK_DIR 内），二选一必填"},
                "code": {"type": "string",
                         "description": "直接给出要执行的 Python 代码（会落到 WORK_DIR 内临时脚本），与 script_path 二选一"},
                "timeout_seconds": {"type": "integer",
                                   "description": "超时秒数（选填，默认 30，上限 300）"},
                "args": {"type": "array",
                         "description": "传给脚本的命令行参数（选填），例如 [\"alpha\", \"beta\"]"},
            },
            "required": [],
        },
        "func": tool_run_python,
    },
}


# ---------- 技能：把工具按用途分组，让用户（尤其手机端）能选 ----------
#
# 每个技能 = 一组工具子集 + 一句技能提示词。
# 模型只会看到这个技能名下的工具，写死"看不到就不存在"，天然不会越界调用。
# tools=None 表示全量工具（通用助手）。

SKILLS = {
    "general": {
        "name": "通用助手",
        "description": "全能模式：管理笔记、查找内容、读写文件都能干",
        "tools": None,
        "system_prompt": "",
    },
    "files": {
        "name": "文件管理",
        "description": "只查不改：列目录、读文件、按名字找、搜内容",
        "tools": ["list_files", "read_file", "glob_files", "search_files"],
        "system_prompt": "你当前处于「文件管理」技能模式：只负责查找、阅读、搜索文件，不要新建或修改任何文件。",
    },
    "writing": {
        "name": "笔记写作",
        "description": "新建笔记、修改内容、追加段落；改之前可以先读原文",
        "tools": ["read_file", "write_note", "edit_file", "append_file"],
        "system_prompt": "你当前处于「笔记写作」技能模式：专注于创建和编辑笔记。要修改已有文件前，先读一遍原文确认内容。",
    },
}

DEFAULT_SKILL = "general"


def known_tool_names():
    """宿主认识的全部工具名。技能安装时用它校验 allowed_tools 只能缩窄、不能扩权。

    要把**已启用的连接器工具**也算进来（mcp__<id>__<tool>），否则：
    连接器是在 main.py 的 startup 事件里加载的（晚于本模块导入），
    此时 REGISTRY 里还没有 mcp__* —— 技能包声明 shell 就会被判成"宿主不存在的工具"，
    于是任何需要终端的技能都装不上。这里显式向 connector_manager 要一次清单，
    避开那个时序坑。加载器不在时（纯脚本、单元测试）退回内置工具即可。
    """
    names = set(REGISTRY)
    try:
        import connector_manager
        names |= connector_manager.bundled_tool_names()
    except Exception:
        pass
    return names


def skill_table():
    """内置技能 + 已安装技能合成一张表：id → 统一结构的技能条目。

    内置技能写在上面的 SKILLS 里（跟着代码升级，不可卸载）；
    后装的技能放在 skills/ 目录（见 skill_store.py），可装可卸。
    重名在安装环节就被拦下，所以这里直接合并即可。
    """
    table = {}
    for sid, item in SKILLS.items():
        table[sid] = {
            "id": sid,
            "name": item["name"],
            "description": item["description"],
            "when_to_use": item.get("when_to_use", ""),
            "tools": item["tools"],
            "system_prompt": item["system_prompt"],
            "source": "builtin",
            "version": "1",
            "path": "",
        }
    for item in skill_store.load_installed(known_tools=known_tool_names()):
        table[item["id"]] = {**item, "source": "installed"}
    return table


def _public_skill(item):
    """给前端的技能条目：名称/说明/来源/工具范围，不给提示词正文。"""
    return {
        "id": item["id"],
        "name": item["name"],
        "description": item["description"],
        "when_to_use": item.get("when_to_use", ""),
        "source": item.get("source", "builtin"),
        "version": item.get("version", "1"),
        "tools": item["tools"],
    }


def get_skills():
    """给前端展示的技能列表（内置在前、后装的在后）。"""
    return [_public_skill(item) for item in skill_table().values()]


def is_valid_skill(skill):
    return skill is None or skill in skill_table()


def get_skill_prompt(skill):
    """技能附带的系统提示词；无技能、通用助手、陌生技能都返回空串。"""
    item = skill_table().get(skill)
    return item["system_prompt"] if item else ""


def get_skill_tools(skill):
    """技能允许的工具集合；None = 不额外缩窄。

    技能只能缩窄：这里返回的名单必须和宿主 REGISTRY 取交集，
    技能包声明了不存在的工具会在安装时就被拒，跑起来不会再扩权。

    skill 也接受「技能 id 列表」（专家启用多技能时用）：返回各技能
    allowed_tools 的并集；只要其中一个技能是 None（不缩窄），整体就返回
    None（不限制）—— 专家只能缩窄，不能比它启用的任一技能更宽。
    """
    if skill is None:
        return None
    if isinstance(skill, (list, tuple, set)):
        items = list(skill)
        if not items:
            return None
        union: set[str] = set()
        for s in items:
            allowed = get_skill_tools(s)
            if allowed is None:
                # 任一技能声明"全部工具" → 并集整体不限制
                return None
            union |= allowed
        return union
    item = skill_table().get(skill)
    if not item:
        return None
    allowed = item["tools"]
    return None if allowed is None else set(allowed)


def get_skill_prompts_union(skill_ids):
    """把多个技能的提示词拼成一段（专家启用多技能时并入系统提示）。"""
    parts = []
    for s in skill_ids or []:
        text = get_skill_prompt(s)
        if text:
            parts.append(text)
    return "\n\n".join(parts)


# ---------- 技能包安装 / 卸载（本地安装，见 skill_store.py） ----------


def _install_source(raw_path):
    """安装源解析：必须是访问根内的一个目录，或一个 .zip 文件。

    复用手机端文件浏览同一套访问根边界 —— 不允许从系统任意目录装东西。
    """
    if raw_path is None or not str(raw_path).strip():
        raise ToolError("缺少 path 参数：请给出技能包所在的目录或 zip 路径。")
    head, rest = _split_access_rel(raw_path)
    root = _find_root(head)
    if root is None or not rest:
        raise ToolError(f"路径不完整：请给出「根/目录」，例如 E:/我的技能包")
    candidate = (root / rest).resolve()
    if not _within_access(candidate):
        raise ToolError(f"路径超出允许范围。只能从 {head} 内的目录安装技能。")
    if candidate.is_dir():
        return candidate
    if candidate.is_file() and candidate.suffix.lower() == ".zip":
        size = candidate.stat().st_size
        if size > skill_store.MAX_PACKAGE_BYTES:
            raise ToolError(
                f"压缩包太大（{round(size / 1000, 1)} KB），"
                f"上限 {round(skill_store.MAX_PACKAGE_BYTES / 1_000_000, 1)} MB。"
            )
        return candidate
    raise ToolError("技能包只能是：一个目录（里面放 SKILL.md），或一个 .zip 压缩包。")


def install_skill_from_path(raw_path):
    """从访问根内的目录 / zip 安装技能包，返回给前端的技能条目。"""
    source = _install_source(raw_path)
    kwargs = {"known_tools": known_tool_names(), "reserved_ids": set(SKILLS)}
    info = (skill_store.install_from_dir(source, **kwargs) if source.is_dir()
            else skill_store.install_from_zip(source, **kwargs))
    return _public_skill({**info, "source": "installed"})


def install_skill_from_zip_bytes(data):
    """从上传的 zip 安装技能包（Web 端"上传技能包"走这条路）。"""
    info = skill_store.install_from_zip_bytes(
        data, known_tools=known_tool_names(), reserved_ids=set(SKILLS)
    )
    return _public_skill({**info, "source": "installed"})


def uninstall_skill(skill_id):
    """卸载后装的技能；内置技能不给卸。"""
    if skill_id in SKILLS:
        raise ToolError(f"「{SKILLS[skill_id]['name']}」是内置技能，不能卸载。")
    skill_store.uninstall(skill_id)


# ---------- 对外只暴露这几个函数 ----------


def _first_sentence(text, cap):
    """精简模式用:取第一句话,超长截断。宁可短,不丢句号语义。"""
    text = " ".join(str(text or "").split())
    if len(text) <= cap:
        return text
    for sep in ("。", "；", ";", "，"):
        idx = text.find(sep)
        if 0 < idx <= cap:
            return text[:idx] + ("。" if sep == "。" else "")
    return text[:cap] + "…"


def _slim_spec(spec: dict) -> dict:
    """把一条完整说明书压成精简版:描述取首句,参数说明截短。

    2026-10 实测:9 个工具全量说明书 3710 字符(8K 窗口的 45.3%),
    越过了成本红线;精简后目标回到 7 工具时代的水平(~2600 以下)。
    开关见 config.TOOL_SPEC_SLIM,默认关。
    """
    fn = spec["function"]
    slim_params = {}
    for pname, pdef in (fn.get("parameters", {}).get("properties") or {}).items():
        if isinstance(pdef, dict):
            # 参数说明整个去掉:参数名大多自解释,质量影响交给基准对照判定
            slim_params[pname] = {"type": pdef.get("type", "string")}
        else:
            slim_params[pname] = pdef
    return {
        "type": "function",
        "function": {
            "name": fn["name"],
            "description": _first_sentence(fn.get("description"), 48),
            "parameters": {
                "type": "object",
                "properties": slim_params,
                "required": fn.get("parameters", {}).get("required", []),
            },
        },
    }


def get_tool_specs(skill=None, connectors=None, slim=None):
    """把花名册整理成模型认识的标准格式，交给连接器发出去。

    skill：按技能过滤工具。None / general 返回全部；其他技能只返回
    该技能名下的工具子集（模型看不到别的工具，就不会去调）。
    connectors：按连接器过滤外部工具。None / 空列表 = 不收窄（专家未指定
    连接器时，所有已启用连接器都可见，与技能语义一致）；非空时只保留
    `mcp__<id>__*` 中 <id> 在 connectors 里的工具。
    """
    allowed = get_skill_tools(skill) if skill is not None else None
    connector_set = set(connectors) if connectors else None
    specs = []
    for item in REGISTRY.values():
        name = item["spec"]["name"]
        if allowed is not None and name not in allowed:
            continue
        # 连接器工具收窄：mcp__<id>__<tool> 只保留指定连接器的
        if connector_set is not None and name.startswith("mcp__"):
            conn_id = name.split("__", 2)[1] if name.count("__") >= 2 else ""
            if conn_id not in connector_set:
                continue
        spec = item["spec"]
        specs.append(
            {
                "type": "function",
                "function": {
                    "name": spec["name"],
                    "description": spec["description"],
                    "parameters": {
                        "type": "object",
                        "properties": spec["parameters"],
                        "required": spec["required"],
                    },
                },
            }
        )
    if slim is None:
        slim = bool(getattr(config, "TOOL_SPEC_SLIM", False))
    if slim:
        specs = [_slim_spec(s) for s in specs]
    return specs


def _pre_write_guard(name, args):
    """写操作的人工审批位置（预留，暂未启用）。

    将来要接"写之前问一句"的权限模式时，在这里拦一道就行 ——
    所有写类工具都从 run_tool 这一个口子进，不用改各个工具函数。
    返回 None 表示放行，返回字符串表示拦下并把这句话交给模型。
    """
    return None


def run_tool(name, args=None, cancel_token=None):
    """执行模型点名的工具，永远返回一段文字，绝不抛异常打断上层流程。

    成功 → 工具产出的文字
    失败 → "[工具执行失败] + 人能看懂的原因"，让模型有机会自己换个参数重试
    """
    args = args or {}
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()

    if name not in REGISTRY:
        available = "、".join(REGISTRY.keys())
        return f"[工具执行失败] 没有名为 {name} 的工具。可用工具：{available}"

    spec = REGISTRY[name]["spec"]
    # "没传这个参数"才算缺；**传了空字符串不算缺**。
    # 这个区别很重要：edit_file 的 new_text 传空字符串是"把这段删掉"的合法用法，
    # 用 .strip() 判空会把它误拦（这个坑真踩过）。
    # 至于传了空字符串但业务上不合法的（比如 path=""），由各工具函数自己报错。
    missing = [key for key in spec["required"] if key not in args or args.get(key) is None]
    if missing:
        hints = "；".join(
            f"{key}（{spec['parameters'][key]['description']}）" for key in missing
        )
        return f"[工具执行失败] 缺少必要参数：{hints}"

    # 只把说明书里声明过的参数传下去，多余的一律丢掉
    clean_args = {k: v for k, v in args.items() if k in spec["parameters"]}

    blocked = _pre_write_guard(name, clean_args)
    if blocked:
        return blocked

    # 说明：文件类工具本身很快，超时保护留给组件⑤（网络类工具才真正需要）
    try:
        result = REGISTRY[name]["func"](**clean_args)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        return result
    except ToolError as err:
        return f"[工具执行失败] {err}"
    except Exception as err:  # 兜底：任何意外都不许把上层打断
        return f"[工具执行失败] 工具内部异常：{type(err).__name__}: {err}"


if __name__ == "__main__":
    # 自检：看看花名册里有什么
    print(f"笔记根目录：{NOTES_ROOT}")
    print(f"共 {len(REGISTRY)} 个工具：")
    for tool in get_tool_specs():
        fn = tool["function"]
        required = fn["parameters"].get("required") or []
        print(f"  - {fn['name']:14s} 必填 {required or '无'}")
