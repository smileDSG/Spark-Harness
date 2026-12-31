"""组件② 原语级工具的断言测试：glob_files / edit_file / append_file / search_files(regex)。

为什么要单独写这一组（而不是接着用 test_tools.py 那种打印式脚本）：
打印式脚本只能靠人眼看，改坏了不看就发现不了。
这组用断言，能自己报出"哪一条没通过、期望什么、实际什么"。

跑法：python test_editing.py
会往 notes/ 里建一个带时间戳的临时文件，跑完自动删（删不掉会提示你手动删）。
"""

import json
import sys
from datetime import datetime

import tools

PASS, FAIL = "PASS", "FAIL"
_results = []
STAMP = datetime.now().strftime("%m%d%H%M%S")
# 注意：write_note 会自己给标题补 .md，所以传给它的标题不能带后缀，
# 否则会生成 xxx.md.md（这个坑测试自己先踩了一次）。
TARGET_BASE = f"_自测编辑_{STAMP}"
TARGET = f"{TARGET_BASE}.md"
SCAN_BASE = f"_自测扫描_{STAMP}"
SCAN = f"{SCAN_BASE}.md"


def _cleanup_residue(verbose: bool = False) -> list[str]:
    """删掉本进程创建的两个自测文件。幂等，退出兜底与末尾都可以调。

    为什么挂在 atexit：收尾原先只在 run_all 末尾跑，而 check() 在 pytest 下
    首个失败就 raise 跳过末尾 —— 实测这样在 notes/ 里堆过 54 个残留，
    把考卷 T2/T5 和真实对话都带偏（回答"A123 已完成"这种合成内容）。
    """
    from pathlib import Path
    removed = []
    for name in (TARGET, SCAN):
        p = Path(tools.NOTES_ROOT) / name
        if p.is_file():
            try:
                p.unlink()
                removed.append(name)
            except OSError as err:
                if verbose:
                    print(f"  删不掉 {name}（本机有文件锁）：请手动删除。{err}")
    return removed


import atexit
atexit.register(_cleanup_residue)


def check(name, got, want):
    ok = got == want
    _results.append((PASS if ok else FAIL, name))
    if ok:
        print(f"  [通过] {name}")
    else:
        print(f"  [失败] {name}\n         期望 {want!r}\n         实际 {got!r}")
        if "pytest" in sys.modules:  # pytest 不看 run_all 的返回值,失败必须抛出才算失败
            raise AssertionError("检查失败: " + str(name))



def contains(name, haystack, needle):
    check(name, needle in (haystack or ""), True)


def section(title):
    print(f"\n{title}")


def call(tool, **args):
    return tools.run_tool(tool, args)


def failed(result):
    """工具是否返回了可读的错误（而不是抛异常）。"""
    return result.startswith("[工具执行失败]")


# ==================== glob_files ====================


def test_glob():
    section("1. glob_files —— 按模式找文件")
    out = call("glob_files", pattern="**/*.md")
    contains("能按 **/*.md 找到 md 文件", out, ".md")
    contains("返回里带文件大小（B 或 KB，小文件用字节）", out, "B")  # _human_size: <1KB 用字节

    out = call("glob_files", pattern="计划*")
    contains("支持前缀通配 计划*", out, "计划")

    out = call("glob_files", pattern="*_绝对不存在的名字_*")
    contains("找不到时给出可读提示", out, "没有找到匹配")

    out = call("glob_files", pattern="../../../etc/*")
    contains("模式里带 .. 被拦住（防越权）", out, "不允许出现")

    out = call("glob_files", pattern="C:/*.md")
    contains("模式里带盘符被拦住", out, "不允许出现")

    out = call("glob_files", pattern="**/*.md", dir="不存在的目录")
    contains("目录不存在时给出可读提示", out, "目录不存在")


# ==================== search_files 的正则能力 ====================


def test_regex_search():
    section("2. search_files —— 原样搜索与正则搜索")
    # 先造一个内容确定的文件，免得结果受已有笔记干扰
    call("write_note", title=SCAN_BASE, content="项目编号 A123 已完成\n项目编号 B456 进行中\n")

    out = call("search_files", keyword="A123")
    contains("默认按原样文字搜（regex 不传）", out, "A123")

    out = call("search_files", keyword=r"[A-Z]\d{3}", regex=True)
    contains("regex=true 时按正则搜", out, "A123")

    out = call("search_files", keyword="[未闭合", regex=True)
    contains("正则写错时给出可读错误（不崩）", out, "正则表达式写错了")
    contains("  并且提示怎么退回去用普通搜索", out, "把 regex 设成 false")

    out = call("search_files", keyword="")
    contains("传了空关键词 → 工具内部拦住", out, "缺少 keyword 参数")

    out = call("search_files")
    contains("压根没传关键词 → 注册表统一拦住", out, "缺少必要参数")
    contains("  并且提示里带上参数说明", out, "要搜的内容")


# ==================== edit_file（最关键） ====================


def test_edit():
    section("3. edit_file —— 精确替换")
    call("write_note", title=TARGET_BASE,
         content="## 时间\n2026-09-14\n\n## 状态\n进行中\n")

    out = call("edit_file", path=TARGET, old_text="2026-09-14", new_text="2026-09-15")
    contains("正常替换成功", out, "已修改")
    after = call("read_file", path=TARGET)
    contains("  改后的内容确实写进去了", after, "2026-09-15")
    check("  旧内容已经不在了", "2026-09-14" in after, False)

    out = call("edit_file", path=TARGET, old_text="根本不存在的原文", new_text="x")
    contains("原文找不到 → 拦住", out, "找不到这段原文")
    contains("  并提示先 read_file 确认原文", out, "先用 read_file")

    # 关键用例：原文出现多次时必须拒绝，否则会改错位置
    call("append_file", path=TARGET, content="进行中")
    out = call("edit_file", path=TARGET, old_text="进行中", new_text="已完成")
    contains("原文出现多次 → 拒绝执行（防改错地方）", out, "无法确定要改哪一处")
    contains("  并教它多带上下文", out, "多带一点上下文")

    after = call("read_file", path=TARGET)
    check("  被拒绝时文件内容没被动过", after.count("进行中"), 2)

    out = call("edit_file", path=TARGET, old_text="## 状态\n进行中\n\n进行中",
               new_text="## 状态\n已完成")
    contains("带上足够上下文后就能唯一匹配", out, "已修改")

    out = call("edit_file", path=TARGET, old_text="一样", new_text="一样")
    contains("新旧内容一样 → 拦住，避免无用功", out, "没有需要修改的内容")

    out = call("edit_file", path=TARGET, old_text="## 状态\n已完成", new_text="")
    contains("new_text 给空字符串 = 删除这段（允许）", out, "已修改")

    out = call("edit_file", path="../../config.py", old_text="a", new_text="b")
    contains("越权路径被拦住", out, "路径超出允许范围")

    out = call("edit_file", path=TARGET, new_text="b")
    contains("缺 old_text 被拦住", out, "缺少必要参数")


# ==================== append_file ====================


def test_append():
    section("4. append_file —— 追加")
    before = call("read_file", path=TARGET)
    out = call("append_file", path=TARGET, content="## 备注\n今天补了一条。")
    contains("追加成功", out, "追加到")
    after = call("read_file", path=TARGET)
    check("  原有内容还在（没被覆盖）", "## 时间" in after, True)
    contains("  新内容加到了末尾", after, "今天补了一条")
    check("  文件确实变长了", len(after) > len(before), True)

    out = call("append_file", path="../越权.txt", content="x")
    contains("越权路径被拦住", out, "路径超出允许范围")

    out = call("append_file", path=TARGET, content="")
    contains("空内容被拦住", out, "缺少 content 参数")


# ==================== 成本可见性 ====================


def test_spec_cost():
    section("5. 工具说明书的上下文成本（容易被忽视）")
    specs = tools.get_tool_specs()
    total = len(json.dumps(specs, ensure_ascii=False))
    print(f"         共 {len(specs)} 个工具，说明书合计 {total} 字符")
    for s in specs:
        fn = s["function"]
        print(f"           {fn['name']:14s} {len(fn['description']):3d} 字说明")
    check("工具数控制在 9 个（多了小模型会选错）", len(specs), 9)
    # 默认交付的是精简说明书（TOOL_SPEC_SLIM，2281 字符）；全量 3710（45%）只作为
    # 最坏情况参照。精简的证据：spec-v1 A/B，工具正确率 0 损失、token -24%。
    check("默认（精简）说明书不超过 8K 窗口的三成（约 2450 字符）", total < 2450, True)


def main():
    print("=" * 60)
    print("组件② 原语级工具测试")
    print("=" * 60)

    test_glob()
    test_regex_search()
    test_edit()
    test_append()
    test_spec_cost()

    # 清理测试文件（atexit 已兜底；这里只是把"已删除"打出来）
    removed = _cleanup_residue(verbose=True)
    if removed:
        print("\n已删除测试文件：" + ", ".join(sorted(set(removed))))

    passed = sum(1 for r, _ in _results if r == PASS)
    failed_n = sum(1 for r, _ in _results if r == FAIL)
    print("\n" + "=" * 60)
    print(f"通过 {passed} / 失败 {failed_n}")
    if failed_n:
        print("有失败项，看上面的「期望 / 实际」")
        sys.exit(1)


if __name__ == "__main__":
    main()
