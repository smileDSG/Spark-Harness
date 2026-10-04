# 示例技能包

这里放的是**可以直接拿去安装的**技能包样例，用来验证「技能市场」这条链路。

注意：本目录不在技能加载目录（`skills/`）里，所以放在这里不会被自动装上，
必须走一次安装动作才会生效 —— 这正是"市场"和"内置"的区别。

## 怎么装

**桌面端**：左侧栏 → 技能市场 → 在输入框里填这个目录的路径 → 安装。

```
E:/workbuddy/2026-09-14-10-19-37/spark-assistant/examples/skill-packages/daily-digest
```

**手机端**：`#/mobile/skills` 页面，或者把整个目录压成 zip 后在同一个页面里"上传 zip 技能包"。

装完之后，对话页的技能条里会多出一个「日报整理」，选中它再下指令，
模型就只会看到这个技能声明的三个工具（`list_files` / `read_file` / `write_note`）。

## 自己写一个

一个技能包 = 一个目录 + 一份 `SKILL.md`：

```
我的技能/
└── SKILL.md
```

`SKILL.md` 的格式与硬性限制见 [技能市场文档](../../docs/skills-market.md)。
最短的合法版本长这样：

```markdown
---
id: my-skill
name: 我的技能
description: 一句话说清这个技能干什么
allowed_tools:
  - read_file
---

（这里开始是系统提示词，写你希望模型在这个技能下怎么干活）
```

`allowed_tools` 是必填的，而且只能是宿主已有工具的子集 ——
技能只能**缩窄**能力，不能给自己加权限。