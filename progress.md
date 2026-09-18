# 工作进度

## 2026-09-18

- 已读取并启用 planning-with-files、improve-codebase-architecture、zoom-out、karpathy-guidelines。
- 已确认课程页面登录状态正常，并看到三门目标课程及进度。
- 已发现当前工作目录包含 Python harness 核心模块、测试文件和 React/Vite Web 界面。
- 下一步：检查项目根目录与配置文件，随后提取课程章节内容。
- 已完成代码地图：确认 harness 已有模型连接、工具注册、循环控制、会话/经验、trace、评测和 Web/SSE 工作台。
- 已确认 RAG/Skill 尚未形成独立模块；当前关键词搜索和 Reflexion 不能直接等同于 RAG/Skill。
- 课程章节标签页存在，但浏览器绑定章节页连续失败，已记录为当前研究限制，不采用绕过浏览器的抓取方式。
- 下一步：读取项目既有设计说明和测试基线，形成分阶段制作方案与验收矩阵。
- 已完成基线自检：循环控制 76/76、流式链路 49/49；工具自检完成；评测判卷自检通过。
- 评测明确显示 `run_python` 是现有能力缺口，T8/T9 已经为后续工具闭环预留验收题。
- 已写入正式方案：`docs/plans/2026-09-18-harness-rag-skill.md`。
- 方案结论：先做 P0 seam，再做 lexical RAG v1、Skill v1、执行审批闭环、trace/eval/UI；不先引入向量库或 Agent 框架。
- 当前任务可交付，但课程逐章细节仍受浏览器章节页绑定错误限制。
