# CareerSim 候选包重建记录

日期：2026-09-27

## 原因

上一版候选包放在 Windows 临时目录，后来被系统清理。原始压缩包未被覆盖，仍保持完整。

## 本次重建

从原始包重新生成候选提交包：

- 缩短 `manifest.json` instruction，避免重复注入完整策略。
- 缩短两个 Skill 的 frontmatter description。
- 为 `cor-career` 和 `cor-window` 增加运行时依赖 contract。
- 保留全部策略正文、references、README 和 design 文件。
- 不改变工具名称、CAP-SNAP、窗口规则、失败条件和策略正文。

## 验收

- 候选包路径：`E:\workbuddy\2026-09-14-10-19-37\spark-assistant\artifacts\CareerSim-BDCI26-solution-v55b-runtime-candidate.zip`
- 候选包 SHA-256：`9280e38bd32e5e2f3f7a7dda63149702dca3cfcbf889781a3f5b9db7a6767022`
- 原始包 SHA-256：`b2dd3d5bbb089a0cab536b1b5cfce7af226ef5e6801f560801bde5fd846d2c19`
- zip 结构：19 个条目，保持 `solution/` 根目录
- manifest JSON：通过
- 两个 Skill contract：通过
- CAP-SNAP 和窗口章节：通过

本次包是可跑局的重建候选版。由于上一版临时文件已经丢失，不能声称与上一版候选包字节级相同。
