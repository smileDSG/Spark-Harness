"""组件② 的实测脚本：把工具的四种情况都试一遍。

运行：python test_tools.py
"""

import tools


def line(title):
    print("\n" + "=" * 50)
    print(title)
    print("=" * 50)


# ---------- 1. 列出目录 ----------
line("1. 列出笔记目录（list_files）")
print(tools.run_tool("list_files", {}))


# ---------- 2. 读文件 ----------
line("2. 读取一份笔记（read_file）")
print(tools.run_tool("read_file", {"path": "notes/计划.md", "max_lines": 8}))


# ---------- 3. 搜索关键词 ----------
line("3. 按关键词搜索（search_files）")
print(tools.run_tool("search_files", {"keyword": "工具", "max_results": 4}))


# ---------- 4. 新建笔记 ----------
line("4. 新建一条笔记（write_note）")
print(tools.run_tool("write_note", {"title": "测试笔记", "content": "这是工具层写的第一条笔记。"}))
print("再写一次同名（应该被拦住，不覆盖）：")
print(tools.run_tool("write_note", {"title": "测试笔记", "content": "这条不该写进去。"}))


# ---------- 5. 参数缺失 ----------
line("5. 参数缺失（模型忘了填 path）")
print(tools.run_tool("read_file", {}))


# ---------- 6. 越权访问 ----------
line("6. 越权访问（模型试图用 ../ 逃出笔记目录）")
print(tools.run_tool("read_file", {"path": "../../config.py"}))
print(tools.run_tool("read_file", {"path": "../.env"}))


# ---------- 7. 不存在的工具 ----------
line("7. 模型瞎点了一个不存在的工具")
print(tools.run_tool("delete_everything", {"path": "/"}))


# ---------- 8. 文件太大 ----------
line("8. 文件过大（把上限临时降到 100 字节试一次）")
origin = tools.MAX_FILE_BYTES
tools.MAX_FILE_BYTES = 100
print(tools.run_tool("read_file", {"path": "notes/计划.md"}))
tools.MAX_FILE_BYTES = origin


line("测试结束")
print("\n当前笔记目录：")
print(tools.run_tool("list_files", {}))
