# CareerSim v60r 工程质量改进 01：入口说明与技能规则一致

## 有什么问题

`v60r` 的 `manifest.json` 仍写着“L7 门票仅早线才够得着”，把冲 M18 与 L7 早线关联起来；同包 `cor-window/SKILL.md` 的 M18 章节已明确指出，这个旧理由在封顶时代失效，应以 §6.0 的 L7 可行性闸判断。两处入口可能让 Agent 对同一目标得到不同理由。

证据：原包 `CareerSim-BDCI26-solution-v60r-20260928.zip`；`cor-window/SKILL.md` M18 段及 §6.0；`策略改动-v60r撤回用法9与判据改净收益级-20260928.md` 也把 manifest 的旧句列为待处理项。

## 用什么思路

保持 M18 抢窗规则和 L7 可行性闸不变，只移除 manifest 中过时的因果判断，改为指向 `cor-window §6.0`。不以这次文案修正推断成绩提升。

## 怎么解决

在当前工作区生成独立候选包 `CareerSim-BDCI26-solution-v60r-engineering-01.zip`。唯一语义改动：

- 原文：`L7 门票仅早线才够得着（§6.0 门票线 M42 需 S≥149）`
- 新文：`L7 是否可达以 cor-window §6.0 可行性闸为准（M42 门票线需 S≥149）`

原 `v60r` 包、原 CareerSim 项目、两个 Skill 正文、九份 reference、其余 manifest 字段均未改动。

## 测试与结果

- 源包 SHA-256：`40f7b0ddd84cfd5fe7535c9e096c7a931d60ab845966b59a7465df3c3e0212f3`
- 候选包 SHA-256：`e80bca74b197508836498209bef3b7ab531f2cf283786a4d5f94ae36f3a0915b`
- 重新打开候选 ZIP 比对：19 个文件，仅 `solution/manifest.json` 字节不同；旧句消失，新句出现，JSON 可解析。
- 用项目的 `validate_submission_contract` 对解压后的候选包校验：通过，`submission_mode=skill_bundle`，技能为 `cor-career`、`cor-window`。
- 完整 `career_sim_runner validate` 未完成：CLI 在检查提交包之前调用 `resolve_instance_ws_url()`，本机缺少该步骤所需的外部程序，报 `FileNotFoundError [WinError 2]`。这不等于候选包格式失败，也不等于完整验证通过。
- 未跑局；终局成绩、加载行为、token 和云端工程质量分均未验证。

## 下一步（待确认）

对照 `v60r` 的实际完整对局，检查 Agent 是否同时遵守两个 Skill 的分工和 L7 可行性闸；再决定是否清理 manifest 内其它重复或过时规则。所有改变策略判断的编辑须单独评估和跑局，不混入本次候选包。
