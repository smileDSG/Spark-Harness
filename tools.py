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
from datetime import datetime
from pathlib import Path

import config

# ---------- 安全底线：硬规矩写在这里，模型说什么都不能越 ----------

PROJECT_DIR = Path(__file__).parent.resolve()
NOTES_ROOT = (PROJECT_DIR / config.NOTES_ROOT).resolve()

# 访问根：手机端能浏览/读/下载/上传的范围，可配多个（见 config.ACCESS_ROOTS）。
# 未配置则退回笔记根，与旧版一致。手机上看到的"虚拟根"就是这组根的列表。
ACCESS_ROOTS = config.ACCESS_ROOTS or [NOTES_ROOT]
# 工作根：agent 只能在这个目录内改动（MVP 的"任务点"）。默认=notes，即未选任务点时不放开。
# 模块级可变，由 set_work_root() 切换；MVP 用全局单一值（单账号自用），多用户隔离放 V2。
WORK_DIR = NOTES_ROOT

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
    root_name = WORK_DIR.name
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

    candidate = (WORK_DIR / _normalize_rel(raw_path)).resolve()

    # 判断是否在允许目录内：要么就是根目录本身，要么根目录是它的上级之一
    if candidate != WORK_DIR and WORK_DIR not in candidate.parents:
        raise ToolError(
            f"路径超出允许范围。只能访问 {WORK_DIR} 目录内的文件，请换一个路径。"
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


def _safe_dir(raw_dir):
    """同样检查，只不过这次要的是一个目录。"""
    text = _normalize_rel(raw_dir) if raw_dir else ""
    candidate = (WORK_DIR / text).resolve()
    if candidate != WORK_DIR and WORK_DIR not in candidate.parents:
        raise ToolError(f"目录超出允许范围。只能访问 {WORK_DIR} 内的目录。")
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
    return access_rel(WORK_DIR)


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


# ---------- 读类工具 ----------


def tool_list_files(dir=""):
    """看看目录里有哪些文件（只看这一层，不往里钻）。"""
    target = _safe_dir(dir)
    entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    if not entries:
        return f"目录 {target.relative_to(WORK_DIR) or '.'} 是空的。"

    lines = [f"目录 {(target.relative_to(WORK_DIR))!s} 下共有 {len(entries)} 项："]
    for item in entries:
        rel = item.relative_to(WORK_DIR)
        if item.is_dir():
            lines.append(f"  [文件夹] {rel}/")
        else:
            size_kb = round(item.stat().st_size / 1000, 1)
            lines.append(f"  [文件]   {rel}  ({size_kb} KB)")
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
    return f"文件 {file_path.relative_to(WORK_DIR)} 的内容：\n\n{body}"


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
        hits.append((item.relative_to(WORK_DIR), item.stat().st_size))

    if not hits:
        return (f"没有找到匹配「{pattern}」的文件。"
                f"可以先调 list_files 看看目录里到底有什么。")

    lines = [f"匹配「{pattern}」的文件共 {len(hits)} 个："]
    lines += [f"  {rel}  ({round(size / 1000, 1)} KB)" for rel, size in hits]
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
                rel = file_path.relative_to(WORK_DIR)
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


# ---------- 写类工具 ----------


def tool_write_note(title, content):
    """新建一条笔记。故意不允许覆盖同名文件，避免把已有内容冲掉。"""
    if not title or not str(title).strip():
        raise ToolError("缺少 title 参数：请提供笔记标题。")
    if content is None or not str(content).strip():
        raise ToolError("缺少 content 参数：请提供笔记正文。")

    safe_name = re.sub(r'[\\/:*?"<>|]', "_", str(title).strip())
    file_path = (WORK_DIR / f"{safe_name}.md").resolve()
    if WORK_DIR not in file_path.parents:
        raise ToolError("文件名不合法，请换一个标题。")
    if file_path.exists():
        raise ToolError(
            f"已存在同名笔记《{safe_name}》。想改它的内容请用 edit_file（改某几行）"
            f"或 append_file（在末尾追加）；想另存一份请换一个标题。"
        )

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    _write_text(file_path, f"# {safe_name}\n\n> 创建时间：{stamp}\n\n{content}\n")
    return f"已新建笔记：{file_path.relative_to(WORK_DIR)}"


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
    return f"已{action}：{file_path.relative_to(WORK_DIR)}"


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
            f"在 {file_path.relative_to(WORK_DIR)} 里找不到这段原文（{_clip(old_text)}）。"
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
    return (f"已修改 {file_path.relative_to(WORK_DIR)}："
            f"把「{_clip(old_text)}」改成「{_clip(new_text)}」（{sign}{delta} 字符）")


def file_effect(name, args, work_root):
    """Verify a completed write using the file, not the tool's prose output."""
    if name not in {"write_note", "edit_file", "append_file"}:
        return None
    root = Path(work_root).resolve()
    if root != WORK_DIR.resolve():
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


def get_skills():
    """给前端展示的技能列表：只要 id / 名称 / 一句话说明，不给工具细节。"""
    return [
        {"id": sid, "name": s["name"], "description": s["description"]}
        for sid, s in SKILLS.items()
    ]


def is_valid_skill(skill):
    return skill is None or skill in SKILLS


def get_skill_prompt(skill):
    """技能附带的系统提示词；无技能或通用助手时返回空串。"""
    if skill in SKILLS:
        return SKILLS[skill]["system_prompt"]
    return ""


# ---------- 对外只暴露这几个函数 ----------


def get_tool_specs(skill=None):
    """把花名册整理成模型认识的标准格式，交给连接器发出去。

    skill：按技能过滤工具。None / general 返回全部；其他技能只返回
    该技能名下的工具子集（模型看不到别的工具，就不会去调）。
    """
    allowed = None
    if skill in SKILLS:
        allowed = SKILLS[skill]["tools"]
    specs = []
    for item in REGISTRY.values():
        if allowed is not None and item["spec"]["name"] not in allowed:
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
