"""技能包（skill_store）单元验收：解析、校验、安装、卸载。

不依赖 HTTP 服务，直接打模块：
    1. SKILL.md 解析与字段校验
    2. 安全边界：工具只能缩窄、包里不许有可执行文件、id 不许撞内置
    3. 安装 → 出现在技能清单 → 工具被正确过滤 → 卸载后消失
    4. zip 安装（含多套一层目录、zip slip 越界）

全程把 SKILLS_DIR 指到临时目录，跑完删干净，不动真实的 skills/。
"""

import sys
import zipfile
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))

import skill_store
import tools

VALID_MD = """---
id: daily-digest
name: 日报整理
description: 把当天零散的笔记整理成一份结构化日报
when_to_use: 用户要求汇总今天的工作记录时
version: "2"
allowed_tools:
  - list_files
  - read_file
  - write_note
---

你当前处于「日报整理」技能模式：先读当天的笔记，再写出一份日报。"""


@contextmanager
def sandbox():
    """把技能目录指到临时目录，并临时开放该目录访问根，让安装/卸载不碰真实 skills/。"""
    with TemporaryDirectory(prefix="skill-test-") as tmp:
        tmp_path = Path(tmp).resolve()
        original = skill_store.SKILLS_DIR
        original_roots = tools.ACCESS_ROOTS
        drive_root = Path(tmp_path.anchor)
        skill_store.SKILLS_DIR = tmp_path
        tools.ACCESS_ROOTS = [*original_roots, drive_root]
        try:
            yield tmp_path
        finally:
            skill_store.SKILLS_DIR = original
            tools.ACCESS_ROOTS = original_roots


def write_package(root: Path, name: str, manifest: str = VALID_MD, extra: dict | None = None) -> Path:
    package = root / name
    package.mkdir(parents=True, exist_ok=True)
    (package / "SKILL.md").write_text(manifest, encoding="utf-8")
    for filename, content in (extra or {}).items():
        target = package / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return package


def expect_error(fn, keyword: str) -> str:
    try:
        fn()
    except (skill_store.SkillError, tools.ToolError) as err:
        message = str(err)
        assert keyword in message, f"报错文案里没提到「{keyword}」：{message}"
        return message
    raise AssertionError(f"本该报错（期望包含「{keyword}」），却通过了。")


# ---------------------------------------------------------------- 解析与校验


def test_parse_valid_manifest():
    info = skill_store.parse_skill_md(VALID_MD, known_tools=tools.known_tool_names())
    assert info["id"] == "daily-digest"
    assert info["name"] == "日报整理"
    assert info["version"] == "2"
    assert info["tools"] == ["list_files", "read_file", "write_note"]
    assert info["system_prompt"].startswith("你当前处于")


def test_reject_missing_allowed_tools():
    text = VALID_MD.replace("allowed_tools:\n  - list_files\n  - read_file\n  - write_note\n", "")
    expect_error(lambda: skill_store.parse_skill_md(text, known_tools=tools.known_tool_names()),
                 "allowed_tools")


def test_reject_unknown_tool():
    text = VALID_MD.replace("  - list_files", "  - rm_rf_everything")
    expect_error(lambda: skill_store.parse_skill_md(text, known_tools=tools.known_tool_names()),
                 "宿主不存在的工具")


def test_reject_bad_id():
    text = VALID_MD.replace("id: daily-digest", "id: ../坏东西")
    expect_error(lambda: skill_store.parse_skill_md(text, known_tools=tools.known_tool_names()),
                 "id 不合法")


def test_reject_empty_body():
    text = VALID_MD.split("---\n\n")[0] + "---\n"
    expect_error(lambda: skill_store.parse_skill_md(text, known_tools=tools.known_tool_names()),
                 "正文不能为空")


def test_reject_missing_frontmatter():
    expect_error(lambda: skill_store.parse_skill_md("# 只有正文", known_tools=tools.known_tool_names()),
                 "frontmatter")


# ---------------------------------------------------------------- 安装 / 卸载


def test_install_dir_then_visible_and_filtered():
    with sandbox() as tmp:
        package = write_package(tmp / "src", "digest")
        info = tools.install_skill_from_path(str(package))
        assert info["source"] == "installed" and info["id"] == "daily-digest"

        ids = [s["id"] for s in tools.get_skills()]
        assert ids == ["general", "files", "writing", "daily-digest"], ids

        assert tools.is_valid_skill("daily-digest")
        assert "日报整理" in tools.get_skill_prompt("daily-digest")
        names = {t["function"]["name"] for t in tools.get_tool_specs("daily-digest")}
        assert names == {"list_files", "read_file", "write_note"}, names

        tools.uninstall_skill("daily-digest")
        assert [s["id"] for s in tools.get_skills()] == ["general", "files", "writing"]


def test_capability_registry_sees_installed_skill():
    import capability_registry

    with sandbox() as tmp:
        write_package(tmp / "src", "digest")
        tools.install_skill_from_path(str(tmp / "src" / "digest"))
        visible = {c.spec.name for c in capability_registry.list_capabilities(skill="daily-digest")}
        assert visible == {"list_files", "read_file", "write_note"}, visible
        tools.uninstall_skill("daily-digest")


def test_reject_script_in_package():
    with sandbox() as tmp:
        package = write_package(tmp / "src", "digest", extra={"scripts/run.py": "print(1)"})
        expect_error(lambda: tools.install_skill_from_path(str(package)), "不允许出现")
        assert not (tmp / "daily-digest").exists()


def test_reject_builtin_id_collision():
    with sandbox() as tmp:
        package = write_package(tmp / "src", "digest",
                                VALID_MD.replace("id: daily-digest", "id: files"))
        expect_error(lambda: tools.install_skill_from_path(str(package)), "重名")


def test_reject_duplicate_install():
    with sandbox() as tmp:
        package = write_package(tmp / "src", "digest")
        tools.install_skill_from_path(str(package))
        expect_error(lambda: tools.install_skill_from_path(str(package)), "已经装过了")
        tools.uninstall_skill("daily-digest")


def test_reject_uninstall_builtin():
    with sandbox():
        expect_error(lambda: tools.uninstall_skill("files"), "内置技能")


def test_reject_uninstall_unknown():
    with sandbox():
        expect_error(lambda: tools.uninstall_skill("nope"), "没有装过")


def test_install_from_zip_with_wrapper_dir():
    with sandbox() as tmp:
        package = write_package(tmp / "src", "digest")
        archive = tmp / "digest.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            # 故意多套一层目录，模拟"右键压缩整个文件夹"的常见产物
            for item in sorted(package.rglob("*")):
                if item.is_file():
                    zf.write(item, Path("digest-package") / item.relative_to(package))
        info = tools.install_skill_from_path(str(archive))
        assert info["id"] == "daily-digest"
        assert tools.is_valid_skill("daily-digest")
        tools.uninstall_skill("daily-digest")


def test_reject_zip_slip():
    with sandbox() as tmp:
        archive = tmp / "evil.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("../../evil.md", "x")
        expect_error(lambda: tools.install_skill_from_path(str(archive)), "越界路径")


def test_reject_install_source_outside_access_root():
    with sandbox():
        # 不属于任何访问根的路径（相对写法）必须被挡在门外
        expect_error(lambda: tools.install_skill_from_path("no-such-root/x"), "路径")


def main():
    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_") and callable(value)]
    failed = 0
    for test in tests:
        try:
            test()
        except Exception as err:  # noqa: BLE001 - 验收脚本要把失败原因原样打出来
            failed += 1
            print(f"[失败] {test.__name__}: {type(err).__name__}: {err}")
        else:
            print(f"[通过] {test.__name__}")
    print(f"\n共 {len(tests)} 项，通过 {len(tests) - failed}，失败 {failed}")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()