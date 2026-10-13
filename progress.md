# 工作进度

## 2026-09-24

- 已读取用户新提供的 Agent 范式文章，并将文章观点与当前 agent_loop.py 的项目事实分开记录。
- 新增 Obsidian 笔记 08 和 09，覆盖 ReAct、Plan-and-Execute、Reflection、Dynamic Replan、Reflexion、模式路由和质量闭环。
- 更新 Obsidian 首页、模块架构、术语与设计决策；本轮只修改文档，没有实施业务代码优化。
- 当前真实模型服务仍未启动；本轮没有把确定性假模型测试当成真实模型集成验证。

## 2026-09-25

- 按用户要求建立长期问题记录机制：新增 Obsidian 笔记 `18-问题台账与故障复盘.md`，后续实机、测试和运行问题统一按“现象 -> 证据 -> 可证伪假设 -> 根因 -> 解决 -> 测试”更新。
- 已补录 ISSUE-001：Windows GBK 终端二维码输出导致后端启动崩溃；记录真实日志、最小降级修复、`test_run.py` 回归和三服务启动验证。
- 已登记 ISSUE-002/003：真实运行 9 轮、14,464 tokens 触发 budget guard，以及同一消息中的乱码；当前均标记为调查中，尚未把推测误写成根因。
- ISSUE-002/003 已定位并修复：llama.cpp SSE 没有 charset，`requests.iter_lines(decode_unicode=True)` 按 ISO-8859-1 解码 UTF-8 中文，导致正文和工具参数 mojibake；改为读取原始 bytes 后显式 UTF-8 解码。
- 新增 charset 缺失的中文正文/工具参数回归；`test_stream.py` 从 54 通过、2 失败恢复为 56/56，通过真实模型最小流式测试和真实 `/agent/stream` 文件读取。
- 真实对比：读取 `计划.md` 从 9 轮、14,464 tokens、9 次工具调用、budget_guard，降为 1 轮、1,735 tokens、1 次工具调用、正常完成；trace `t202609251722220bc9`。
- 新登记 ISSUE-004：Windows 下启动器进程与实际监听 Python 进程分离，首次“重启”未加载新代码；已通过端口 PID 精确替换完成验证，后续补标准 restart 脚本。
- 新登记 ISSUE-005：用户输入 `计划,md` 后，`read_file` 返回通用非法扩展名错误，Agent 没有查询真实目录或提供最接近的 `计划.md` 候选；已通过 trace `t202609251725546c2e` 定位。
- ISSUE-005 下一步方案已明确：增加独立路径候选解析、结构化 path error/candidates；只读唯一高置信候选可恢复，写入必须 ASK_USER 确认并通过现有 Checkpoint 恢复。
- 完成 Phase 19 首轮实机写入验收：`改一下那份笔记 -> 测试笔记.md` 成功恢复同一 run，`read_file` 单次执行；后续 `append_file` 单次执行，文件中目标文本仅出现一次。
- 实机同时暴露 ISSUE-006：恢复文件名后 Controller 过早 FINISH，没有继续询问修改内容；第三句写入要求创建了新 run，因此多轮槽位补全和完整编辑任务同 run 闭环尚未通过。
- 已在 `17-RunState与Checkpoint实践.md` 记录真实验收的通过项、失败项和证据；下一步增加 TaskIntent/intent_slots 与 pending_input_kind。
- 完成 ASK_USER 后浏览器刷新实机测试：SQLite 中旧 run `rf58...` 仍为 paused，但前端刷新后丢失 `currentId/pendingRunId`，输入 `测试笔记.md` 创建新 run `rba5...`。
- 新登记 ISSUE-007：缺少刷新后的 UI 状态恢复协议。后端需提供 session pending-run 查询，前端需恢复 lastSessionId，并以服务端 Checkpoint 为权威重新设置 pendingRunId。
- 完成后端真实进程重启恢复测试：后端 PID 从 `8972` 更换为 `34288`，paused Checkpoint `rdefa619...` 跨进程保留；用户输入文件名后沿用同一 run_id，`read_file` 仅执行一次。
- 复测进一步确认 ISSUE-006：回答正文虽询问具体修改内容，Controller 却返回 FINISH，最终 `stopped_by=done`、Checkpoint=completed、UI 显示“正常完成”；自然语言提问和结构化运行状态不一致。
- ISSUE-006 已完成 TDD 最小修复：RunState 新增 `pending_input_kind/target_file/edit_instruction`；文件名恢复后成功读取但缺修改要求时，Controller 再次返回结构化 `ASK_USER(edit_instruction)`，而不是 completed。
- 新增完整三轮行为回归：两次恢复都保持同一 run_id，工具序列严格为 `read_file -> edit_file`，每个工具只执行一次，最终才 completed；`test_run_state.py` 8/8。
- 修复过程中发现 `resume_answer` 会持续屏蔽新问题的兼容回归；改为恢复答案只在一次 EXECUTE 周期内有效，随后消费。最终 Loop A 116/116、Checkpoint 2/2、Stream 56/56、Contracts 38/38、Python 编译、Web 构建和 diff check 通过。
- ISSUE-006 当前标记为“待实机验证”；下一步只需真实浏览器走 `模糊编辑 -> 文件名 -> 修改要求` 三轮链路。
- ISSUE-006 真实模型 API 前两轮通过：session `s20260925181555998`、run `r5ba9cddb2b574e6cb4114199d02a422f`；回复文件名后 run_id 不变，工具只有一次 `read_file`，返回 `ASK_USER(edit_instruction)`，Checkpoint 保持 paused。
- 当前模型 8080、修复后端 8000、Vite 5173 均健康；剩余仅浏览器第三轮真实写入与 UI 状态验收。
- ISSUE-006 浏览器实机最终验收通过：session `s20260925181720896` 三轮状态为 `ask_user -> ask_user -> done`；run `rb80f230579c946f595cf117fb8dcade0` 最终 completed，两个 action 分别完成读取和追加。

## 2026-09-26

- 开始 Phase 20 Capability Registry / ApprovalGate 兼容切片：把工具能力元数据和审批判断独立出来，但不改变当前 `tools.run_tool()` 的跑局行为。
- 新增 `Capability` 和 `ApprovalDenial` 契约；Capability 包含 `kind/risk/approval/timeout/max_output/idempotent`，ApprovalDenial 用于区分策略拒绝和工具执行失败。
- 新增 `capability_registry.py`：从现有 `tools.REGISTRY` 生成能力，不复制工具函数；支持 `legacy` 和 `strict` 两种策略，沿用 Skill 工具过滤规则。
- 新增 `approval_gate.py`：`check()` 返回 allow（`None`）、`ApprovalRequest` 或 `ApprovalDenial`；未知能力默认拒绝；本轮只维护内存 pending，不接管 Checkpoint。
- 新增测试 `test_capability_registry.py` 6/6、`test_approval_gate.py` 5/5；`test_contracts.py` 38/38 通过。
- 并行 py_compile 曾因 Windows 多进程竞争同一 `__pycache__` 文件出现 `WinError 5`；业务测试未受影响，后续改为串行编译复核。
- 本轮未修改 `_drive()` 和 `tools.run_tool()`，未改变真实 Agent Loop 的工具执行、SSE、Checkpoint 和前端行为。下一步先做串行全回归，再决定是否将 Gate 以旁路 trace 接入。
- `notes/测试笔记.md` 中“ISSUE-006 实机复测通过”只出现一次；截图、trace、checkpoint 和文件副作用相互吻合，ISSUE-006 正式更新为“已验证”。

- 开始 Phase 19 RunState / Checkpoint：先新增 RunState 契约 RED 测试，确认公共导入缺失后补最小 schema 与导出；JSON round-trip 测试 1/1 通过。
- Phase 19 RunState / Checkpoint 已完成：新增 `schemas/state.py`、`run_state.py`、`checkpoint_store.py`，支持 JSON 状态、受控迁移、SQLite save/load/delete、版本拒绝和 raw snapshot 保留。
- `agent_loop.run()` 新增可选 `session_id/resume_run_id/resume_answer`；ASK_USER 保存 paused checkpoint，恢复沿用原 run_id 并跳过 done step。
- `_drive()` 接入 action_id 去重：已完成动作回放保存的 observation，并在 trace 标记 `checkpoint_replay`；`write_note/edit_file/append_file` 在执行前强制保存 pending checkpoint。
- 同步 API、SSE、Python 异步流和 React 工作台已接通恢复协议；前端 ASK_USER 后自动把下一条用户输入作为 resume_answer 续回原运行。
- 最终自动化：RunState 6/6、Checkpoint 2/2、contracts 38/38、Prompt Context 18/18、RunEvent 10、runtime budget 36/36、runtime context 49/49、loop 116/116、stream 54/54、memory 本地 10/10、tools 自检、py_compile、Web build 和 git diff --check 全部通过。
- 新增 Obsidian 笔记 `17-RunState与Checkpoint实践.md`；真实模型、浏览器刷新、真实写入和设备中断保留给实机验收，不把确定性测试误报为真机结果。

- 开始研究 OpenClaw、Pi Agent、OpenHands、SWE-agent 与 LangGraph 对当前 Agent Loop 的借鉴价值。
- 已读取当前仓库的 `agent_loop.py`、`runtime_context.py`、`budget.py`、`tracer.py`、`schemas/` 与既有优化方案。
- 外部 GitHub raw 访问受本机 SSL/网络限制，审批请求超时；未把外部源码细节误报为已核验。
- 形成初步判断：当前最值得借鉴的是 action/observation 契约、session checkpoint、事件流/轨迹回放、ContextPack 分段预算、能力/权限 seam；暂不引入完整多 Agent 或图框架。
- 新增 `docs/plans/2026-09-25-open-source-harness-comparison.md`，写入项目对比、证据边界、P0/P1/P2 改造顺序、文件落点和验收矩阵。
- 新增 Obsidian 笔记 `docs/obsidian/11-开源Harness对比与Spark Agent Loop借鉴.md`，并更新 `docs/obsidian/README.md` 索引。
- 本轮只修改研究/规划文档，未修改业务代码；下一步可按文档第 9 节从 Action/Observation 代码切片开始。
- 新增 `docs/plans/2026-09-25-agent-loop-concrete-modification-plan.md`，将改造拆成 ToolAction/Observation、RunEvent、PlanStep/Verdict、PromptContextPack、RunState/Checkpoint、Capability/Approval、Trajectory Eval 七个独立切片。
- 每个切片给出了修改文件、目标 Interface、兼容策略、测试与完成门槛；第一轮明确只实现 ToolAction/Observation，完成后停止等待指示。
- 新增 Obsidian 笔记 12，并更新首页索引。本轮仍未修改业务代码。
- 根据用户的实习准备目标，新增 `docs/obsidian/99-Agent应用开发学习笔记模板.md`，并在 Obsidian 首页固定“问题 -> 思路 -> 解决”笔记规范。后续笔记同时包含测试、效果、面试表达、练手任务和简历表述。
- 开始实施第一轮代码切片：ToolAction / ToolObservation。采用逐个行为的 RED -> GREEN 流程，保持数据库、SSE、前端和公开 `run()` 结果不变。
- 第一轮 ToolAction / ToolObservation 已完成：新增契约和导出，`_drive()` 将模型调用归一化为动作与观察，trace 新增 action_id/ok/error_kind/retryable/truncated。
- 测试中发现并修复“参数是合法 JSON 数组时 Pydantic ValidationError 逃出 Loop”的边界；现在非法 JSON 和非对象 JSON 都转为 `invalid_arguments` 且不会执行工具。
- 最终回归：contracts 30/30、runtime context 40/40、loop A 组 90/90、stream 49/49、tools 自检完成、py_compile 与 git diff --check 通过。真实模型服务未启动，集成测试跳过 1 项。
- 新增 Obsidian 实践笔记 `13-ToolAction与ToolObservation实践.md`。本轮按约定停止，不开始 RunEvent 切片。
- 第二轮 RunEvent 切片已完成：新增 `schemas/event.py` 和 `run_events.py`，由 EventSink 统一生成 sequence、run_id、trace_id、action_id 与事件信封。
- `agent_loop.run()` 已接入标准事件流，返回值新增 `run_events`；旧 `run(emit=...)` 参数、SSE 事件名称、顺序和原有结果字段保持兼容。
- 工具 `action_requested` 与 `observation_received` 共享 action_id，观察事件携带 ok/error_kind/retryable/truncated。
- `tracer.py` 支持 RunEvent 与旧 tool_trace 双协议；旧 SQLite 表会自动补 sequence/action_id 列，工具排行与失败统计继续兼容。
- EventSink 将流式消费者视为旁路：emit 回调抛异常时仅记录警告，不中断 Agent Loop。
- 最终回归：RunEvent 10 项、contracts 32/32、runtime context 40/40、loop A 组 90/90、stream 49/49、tools 自检完成、py_compile 与 git diff --check 通过。真实模型服务未启动，集成测试跳过 1 项。
- 新增 Obsidian 实践笔记 `14-RunEvent实践.md` 并更新知识库索引。本轮按约定停止，不开始 PlanStep / ReflectionVerdict 切片。
- 开始第三轮 PlanStep / ReflectionVerdict 切片：已新增结构化契约、旧 Step 双向 Adapter、旧/新 Reflection JSON 兼容解析。
- `_reflect()` 已实际返回并保存 ReflectionVerdict；调度器优先读取 next_action，Replan 必须同时具备明确 missing 和合法 trigger。
- 第三轮 PlanStep / ReflectionVerdict 切片完成：新增旧 Step 双向 Adapter、结构化 carried context、公开 `plan_steps` 返回和 JSON 序列化验证。
- Replan 会过滤已完成步骤和同批重复步骤；只有真正新增步骤才增加 `replan_count`，新增步骤会递增 `plan_version`。
- TDD 过程中发现 Adapter 曾误插入 `_parse_json_object()` 函数体，导致 JSON 解析返回 `None`；已修复函数边界并恢复全部状态机回归。
- 新增 Obsidian 实践笔记 `15-PlanStep与ReflectionVerdict实践.md` 并更新知识库索引；本轮完成后停止，不开始 PromptContextPack。
- 最终回归：contracts 35/35、RunEvent 10 项、runtime context 40/40、loop 116/116、stream 49/49、tools 自检、py_compile 与 `git diff --check` 全部通过；真实模型端到端测试因 `127.0.0.1:8080` 未启动跳过 1 项。
- 开始第四轮 PromptContextPack 切片：范围限定为统一估算、分段上下文、历史超长保护、压缩报告与最小 Loop 接入，不提前实现 RAG、Checkpoint 或额外模型摘要。
- 第四轮 PromptContextPack 切片完成：新增 `ContextSection/PromptContextPack`、统一 `estimate_tokens()`、`PromptContextBuilder` 与 `prepare_messages()`。
- Agent Loop 的 direct/react/plan/controller/reflect/replan/summary 调用均记录带 `stage` 的上下文包；公开 `run()` 结果新增 `context_packs`，旧字段保持不变。
- 修复“最近单条历史超限导致 history 为空”；工具链压缩会优先省略旧成功正文，保留 system、当前目标、最新失败和路径证据，并将动作写入 `compression_actions`。
- BudgetLedger 新增 `context_estimates` 观测快照，按 system/history/skill/retrieval/tool_result/output 分项记录，但不重复计入模型返回的实际 `tokens`。
- 最终回归：contracts 38/38、Prompt Context 18/18、RunEvent 10 项、runtime budget 36/36、runtime context 49/49、loop 116/116、stream 49/49、memory 本地 10/10、tools 自检、py_compile 与 `git diff --check` 全部通过；真实模型端到端测试因 `127.0.0.1:8080` 未启动跳过 1 项。
- 新增 Obsidian 实践笔记 `16-PromptContextPack与上下文压缩实践.md` 并更新知识库索引；本轮按约定停止，不开始 RunState / Checkpoint。
- TDD 中发现 Adapter 误插入 `_parse_json_object()` 函数体导致 JSON 解析回归，已修复函数边界并恢复全部既有状态机测试。当前 loop A 组 105/105。

- 按用户要求跳过第 17 篇网页，不抓取其内容。
- 基于已保存的第 6、7、15 篇资料和当前 agent_loop.py 完成综合分析。
- 新增 docs/plans/2026-09-25-agent-loop-context-task-reflection-optimization.md，形成上下文工程、任务拆分、反思质量门、受限 Replan、DAG 和评测基线方案。
- 新增 Obsidian 笔记 10，并更新 Obsidian 首页索引。
- 本轮只修改方案和研究文档，未修改业务代码；未执行真实模型集成测试。
- 第一轮代码切片完成：新增 ModeDecision 契约，新增结构化模式决策入口，并将 mode_decision 追加到 run() 结果。
- 保留旧 _choose_mode() 字符串接口，未改变 direct/react/plan 原有路由行为。
- 测试结果：test_contracts.py 26/26、test_loop.py --only-a 77/77、test_runtime_context.py 40/40、test_stream.py 49/49、py_compile 通过、git diff --check 通过。
- 真实模型服务仍未启动，本轮只验证确定性逻辑和假模型链路。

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
- 浏览器自动化已恢复，已逐章读取 AI Coding 课程 1-10 章主线正文并落入 `findings.md`；第 2 章读取到小结，其余读取到章节首节正文。
- 下一步：通过课程中心定位 RAG 实战指南和 Skill Engineering，按同样标准读取并修订最终方案。
- 本轮早期记录的“RAG 正文不可读”限制已由用户提供的 99 张截图解除；此前三条限制记录保留为过程审计，不再作为当前状态。
- 用户提供 99 张课程截图；已确认并整理 RAG 第 2.1 到第 10.3 节正文，首张为文档加载，末张为监控指标体系。
- 已把 RAG 截图证据和逐章“课程原则 -> 当前文件/接口 -> 验收指标”映射补入 `findings.md` 与正式方案。
- 早期“Skill 正文只有章节标题”的记录已被后续截图补充更新；仍保留证据边界：本批截图覆盖 Skill `3.1–10.5`，不覆盖 `1–2` 正文。
- 用户补充 107 张 Skill 截图；已整理 Skill `3.1–10.5` 正文，覆盖触发字段、输入输出契约、复杂目录、五种模式、MCP/权限、Subagent、四层评测、自进化和 Plugin 验收。
- 已将 Skill 逐章映射补入 `findings.md` 与正式方案；Skill `1–2` 正文不在本批截图中，仍单独标注证据边界。
- 三门课程的工程化研究方案已完成；当前只修改研究文档，尚未修改业务代码。
- 用户要求整合全部方案并拆成独立 Module；新增 `docs/plans/2026-09-18-harness-modular-blueprint.md`，包含 M00-M15 的职责、Interface、依赖、独立验收、并行关系和制作 Wave。
- 模块化蓝图已完成文档检查；`git diff --check` 通过。本轮未运行业务测试，因为没有修改业务代码。
- 用户反馈模块蓝图过于概括；新增 `docs/guides/2026-09-18-harness-optimization-guide.md`，补充现状判断、渐进迁移、RAG/Skill/执行详细做法、Trace/四层评测、API 接入、失败定位和第一版验收清单。
- 用户要求将上面的资料整理成 Obsidian 笔记；确认没有现成 vault，且 `notes/` 是运行时业务数据目录，采用独立 `docs/obsidian/` vault，不覆盖原文档。
- 已建立 Obsidian 首页及 8 篇互链笔记：总览、AI Coding、RAG、Skill、模块架构、实施路线、质量评测、安全与术语决策；采用 YAML frontmatter 和双链。
- P0 契约验收完成：`test_contracts.py` 24/24、`test_loop.py --only-a` 77/77、`test_stream.py` 49/49、`test_tools.py` 通过、`test_agent.py` 与 `test_resilience.py` 通过。修复 `test_stream.py` fake_run 未兼容生产 `skill` 参数的测试回归；未修改生产逻辑。
## 2026-09-26 多轮任务状态增强

- 用户确认开始实施，并要求持续记录每次问题、原因、解决方式和验证结果，用于 Agent 应用开发面试准备。
- 读取 `task_plan.md`、`findings.md`、`progress.md` 和当前 RunState/Checkpoint 实现，确认 M02 PromptContext、M03 PlanStep、M07 Checkpoint 已有第一版。
- 第 18 篇新增工程要求：`core_intent`、`current_subtask`、`pending_tools`、`context_snapshot`、`task_id`、`turn_id`、`state_version`、`workflow_version`、状态阶段和外部副作用幂等关联。
- 本轮切片范围限定为契约和状态控制器，不直接改工具执行路径；先用 RED 测试固定版本递增、pending action 列表同步、意图/上下文快照和 operation_id。
- 完成 `RunState` 多轮字段：`task_id`、`turn_id`、`state_version`、`workflow_version`、`core_intent`、`current_subtask`、`context_snapshot`、`phase`、`pending_tools`。
- 完成 `RunStateController` 状态迁移：阶段白名单、旧版本拒绝、每次有效提交递增版本、pending action 集合维护、暂停/恢复/完成/失败阶段同步。
- 自动生成的 `operation_id` 改为 `op-{action_id}`，确保恢复后同一动作拥有稳定幂等关联；显式传入的 operation_id 保持不变。
- `_sync_run_state()` 已将目标、当前子任务、目标文件、编辑指令和核心意图写入 checkpoint；恢复同一 run 时 `turn_id` 递增。
- TDD 结果：新增状态字段、版本控制、pending 工具、稳定 operation_id 测试全部通过；状态测试 12/12，Checkpoint/契约/上下文/事件预算回归 34/34，Loop A 116/116，Stream 56/56。
- 新问题记录：仓库测试部分采用自定义 Python 入口，不能把 pytest 参数和 fixture 直接套用；并行 py_compile 仍可能竞争 Windows `__pycache__`，需串行复核。
- 下一步：执行完整确定性回归、检查 diff、补面试学习笔记，并评估是否把状态 phase 事件接入 RunEvent（本轮暂不改工具执行路径）。
- Phase 22 关键回归完成：状态/Checkpoint 14/14、契约/上下文/事件/预算 46/46、Loop A 116/116、Stream 56/56、Capability Registry 6/6、ApprovalGate 5/5、工具自检通过、内存 `compile()` 语法检查通过、`git diff --check` 通过。
- `test_memory.py` 本地历史检查 11/12 通过；唯一未通过项是 `/health` HTTP 冒烟，因为当前服务未启动，已记录为环境集成门槛，不归因于本轮代码。
- 已新增 Obsidian 实践笔记 `19-多轮任务状态字段与版本控制实践.md`，并加入 `README.md` 索引；包含问题、原因、解决、测试证据、面试表达和练手任务。
- Phase 21/22 的实现与问题记录已闭环；后续工作是独立的 compare-and-swap/租约、phase RunEvent 和刷新恢复接口，不在本轮提前实现。
- Phase 23 已完成：Checkpoint 新增独立 `state_version` 列，`save_checkpoint(expected_state_version=...)` 使用 SQLite 条件更新实现 CAS；旧 writer 覆盖新状态时抛出 `CheckpointConflictError`。
- 新增 `run_leases` 表和 `acquire_lease/renew_lease/release_lease`，恢复运行按 `run_id` 抢占 60 秒租约；未过期租约拒绝第二 worker，过期后允许接管。
- `agent_loop.run()` 已接入租约和 CAS：恢复前记录数据库版本，恢复产生的新版本按旧版本 CAS 提交，正常收口释放租约；高风险 checkpoint 冲突仍会被严格路径阻止。
- TDD 结果：Checkpoint CAS/租约 5/5，RunState 恢复回归 12/12；期间发现并修复“resume() 先递增内存版本导致首个 checkpoint CAS 冲突”。
- 新问题记录：过期租约测试不能使用 `ttl_seconds=0`，因为 API 明确要求 TTL >= 1；改为直接写入过期 SQLite 行，避免 sleep 和不稳定时序。
- Phase 24 待做：提供按 `session_id` 查询 paused checkpoint 的接口，让浏览器刷新后能从服务端重新水合 pending run。
- Phase 24 已完成：新增 `GET /sessions/{session_id}/pending-run`，服务端按 session 所属用户查询最新 paused checkpoint，completed 和其他用户状态不可见。
- React 工作台保存 `spark.lastSessionId`；刷新后先恢复最近 session 和消息，再从服务端恢复 `pendingRunId`，不再依赖 React 内存状态。
- 新增 `test_pending_run.py`，接口/权限/paused/completed 场景通过；后端新增测试合计 20/20。
- 前端 `npx tsc --noEmit` 通过，Vite 使用临时 `dist-phase24` 输出目录构建通过；默认 dist 清理因 Windows 文件占用触发 EPERM，已记录为构建环境问题。
- 下一步进入 Phase 25：将 phase 变化写入 RunEvent，补齐恢复状态的可观测性；暂不实现长期 Memory 自动摘要。
- Phase 25 已完成：新增标准 `phase_changed` RunEvent，payload 包含 `from_phase`、`to_phase`、`state_version`；旧 SSE 旁路映射为 `phase` 事件。
- `RunStateController` 接收 phase 观测回调，在状态提交和版本递增后发事件；观测回调失败只记录日志，不回滚状态。
- Agent Loop 已将 phase 事件接入现有 EventSink，因此 Trace、`run_events` 和流式消费者共享同一序列号轨迹。
- TDD 结果：RunEvent/RunState/Checkpoint/Pending-run 32/32，Stream 56/56，Loop A 116/116；新增阶段事件顺序和兼容投影测试通过。
- 本轮发现并修复：回调最初设计为关键字参数，和 `list.append` 等通用消费者不兼容；统一为单个 payload 字典接口。
- Phase 26 已进入实现：外部副作用结果查询、崩溃窗口恢复和 exactly-once 边界单独记录在本阶段；不把它伪装成仅靠 checkpoint 可解决的问题。

## 2026-09-26 Phase 26：外部副作用结果查询与崩溃恢复

- 问题：高风险写操作在 pending checkpoint 后、completed checkpoint 前崩溃时，单靠 RunState 无法知道外部副作用是否已经发生。
- 解决：新增 `operation_records` ledger，按稳定 `operation_id` 保存 `started/succeeded/failed` 和可回放 `ToolObservation`；恢复前按 `run_id` 校验归属。
- 恢复策略：已知成功回放且不重复执行；不可重试失败回放失败；可重试失败清理本次 pending 后用同一 operation_id 重试；只有 started/未知结果才进入 `operation_confirmation`，要求用户明确回复。
- 发现并修复：成功终态不能被迟到 started 降级；跨 run operation 不能回放；可重试失败不能加入 completed action；普通无 checkpoint 请求不应写 ledger。通过单调终态、`OperationConflictError`、retryable 语义和 `operation_ledger` 显式开关修复。
- 高风险执行顺序固定为：pending checkpoint -> operation started -> tool -> observation -> completed checkpoint；新增顺序测试锁定该约束。
- 测试证据：Phase 26 相关回归 29/29；契约、状态、checkpoint、恢复、事件、Prompt Context 和 Runtime 回归 63/63。
- 面试重点：CAS 防旧状态覆盖，Lease 防并发 worker，Ledger 提供外部结果查询，operation_id 提供稳定关联；本地 checkpoint 仍不能单独实现严格 exactly-once。

## 2026-09-26 Phase 27：多进程恢复压力测试与真实浏览器验收

- 完成多进程 CAS 竞争测试：两个 Windows `spawn` worker 同时从同一 `state_version=1` 提交，只有一个保存成功，另一个收到 `CheckpointConflictError`。
- 完成多进程 Lease 竞争测试：两个 worker 同时抢同一 `run_id`，只有一个 owner 获得租约，另一个收到 `LeaseConflictError`。
- 服务验收：后端 `/health` 返回 200，前端 Vite 首页返回 200；`npx tsc --noEmit` 和 `npx vite build --outDir dist-phase27` 通过。
- 新增 HTTP 级恢复闭环测试：从 session 查询 paused `pending-run`，再通过 `/agent` 携带 `resume_run_id/resume_answer` 恢复，接口参数和返回结果均通过。
- 真实浏览器验收受环境限制：CUA 初始化失败，错误为 `failed to write kernel assets: 系统找不到指定的路径`。因此未宣称截图级刷新恢复通过，保留为下一次环境恢复后的验收门槛。
- 新增 Obsidian 笔记 `25-多进程恢复与浏览器验收实践.md`，记录测试分层、故障边界和面试表达。

## 2026-09-26 Phase 28：长期 Memory 数据模型与检索边界

- 问题：Session History、RunState、Reflexion 和 RAG 都可能被称为“记忆”，但生命周期、可信度和 Context 用法不同；项目原先没有独立长期 Memory 模型。
- 解决：新增 `MemoryItem` 契约和 `memory_items` SQLite 存储，字段包括 owner、scope/scope_id、kind、key、content、source、confidence、importance、tags、status、过期时间。
- 检索：按 owner 和 scope 隔离，过滤 expired/superseded/deleted，第一版使用可解释的词法匹配和确定性排序。
- 写入准入（Phase 28 初版）：默认只允许 `user_confirmed`；当时暂留显式放行开关。Phase 29 已移除绕过路径，其他来源必须先 propose/review。
- Phase 28 暂不自动注入 Prompt；此边界在 Phase 29 完成 owner/scope 检索和分段预算后已更新。
- 测试证据：Memory 存储/检索 4/4；Contracts、Python compile 和既有回归继续通过。

## 2026-09-26 Phase 29：Memory 审核、冲突和 Context 注入

- 问题：Memory 候选未审核不能进入 Prompt；已审核事实虽可检索，但没有与 history/retrieval 独立预算，且入口没有把认证 owner 传入 Agent Loop。
- 解决：候选审核按 owner 校验且只能执行一次；批准、写入 active Memory、同 key 旧值 supersede 在同一事务内完成；直接保存只允许 `user_confirmed`。
- Agent Loop 仅按认证 owner 召回 user 范围和当前 session 范围 Memory；无 owner 的本地调用不检索。
- 同 key 的跨 scope 冲突按范围优先级解决：当前 session 记忆覆盖 user 默认值。
- Context：PromptContextPack 新增 `memory` section 和预算类别。Memory 按 importance/confidence/更新时间排序；预算不足时整条跳过，不截断事实，并记录压缩动作。
- 验证：Prompt Context 26/26；Memory store + HTTP owner 传递 9/9；真实 Agent Loop Memory 注入 E2E 1/1；Stream 57/57；Loop A 116/116；8 个 Python 模块 AST 语法检查通过。
- 环境问题：并行和串行 `py_compile` 都因 Windows `__pycache__` 的 WinError 5 失败；不写缓存的 `ast.parse` 验证通过，`git diff --check` 通过。
- 工程问题：自动审批通道连续返回 503，补丁未执行；恢复后按同一审批流程应用。另有两次 patch 上下文不匹配，均通过重新读取实际文件并按当前内容拆分补丁解决。
- 新增 Obsidian 笔记 `27-Memory审核与Context注入实践.md`，记录问题、根因、解决、验收和面试表达。

## 2026-09-26 Phase 30：LoCoMo 实机评测

- 下载 LoCoMo 官方仓库到系统临时目录，只将数据路径作为评测输入；不触碰现有账号、会话或 Memory 数据库。
- 增加 `eval_locomo.py` 和 `test_eval_locomo.py`，以临时 SQLite 和关闭 Reflexion 的方式运行真实 Agent Loop + Spark。
- 2 段对话各 25 道题，baseline/oracle 各 50 次，0 执行错误；50/50 oracle 题目完整注入其标注证据。
- 首题暴露相对日期丢失问题，适配器补入 session 时间戳；观察到模型仍有日期换算错误。
- 中文输出使英文词面 F1 全部失真；改为逐题保存原答案，词面分数仅作诊断，待人工语义判分。
- 自动测试 `test_eval_locomo.py` + Memory E2E：3/3；AST 和 `git diff --check` 通过。
- 人工抽查两段各前 10 题：baseline 0/20 正确；oracle 6 正确、5 部分正确、9 错误，判分口径和题号见 Obsidian 笔记 28。

## 2026-09-26 Phase 31：正式评测协议

- 将上一轮明确标记为探索性 pilot；核查其题型分布 1:17、2:28、3:3、4:2、5:0，发现不能外推完整数据集。
- 编写正式实验协议：8 段 conversation 留出集、类别分层抽样、A/B/C/D 对照、3 次重复、语义判分、错误漏斗、预算/成本记录和预设门槛。
- 明确当前仅完成 A/B pilot；C 词法真实召回和 D 自动 Memory 尚未执行，不用 oracle 成绩冒充产品成绩。

## 2026-09-27 Phase 32：LoCoMo 开发集补测和报告

- 完成 QA 无泄漏的词法检索 C 组：50 题、0 运行错误，Evidence Recall@8 为 15/78=19.2%；400 条结果全部注入，0 次 Memory 预算丢弃。
- 补测类别 5：10 题 × A/B/C，0 运行错误；B 的 3 条非拒答经原始对话核对均为人物归因错误。
- 完成 `docs/reports/2026-09-27-locomo-development-evaluation.md`，包含设计、指标、目标对比、错误漏斗、数据版本与复现边界；更新 Obsidian 笔记 28。
- `source_ref` 在审核后变成候选 ID，评测原始 `dia_id` 改存 metadata，并增加回归测试。
- `python -m pytest -q test_eval_locomo.py test_agent_memory_e2e.py`：4/4；`git diff --check` 通过（仅现有换行提示）。正式留出集、三次重复和全量人工评分仍待执行。

## 2026-09-27 Phase 33：下一轮实验执行设计

- 核查 8 段留出对话的可定位题容量：类别 1～5 分别为 236、257、78、726、375，支持每类固定抽 20 题。
- 新增 `docs/plans/2026-09-27-locomo-next-experiment-design.md`：E0 开发集盲评分、E1 仅开发集选择 C1、E2 100 题 × 3 次 × 4 组留出运行、E3 评分和按对话聚合报告。
- 明确 C1 候选和预设选择规则、类别 5 单独评分、停止条件、原始日志字段与脚本能力缺口。当前只完成设计，尚未运行正式留出集。

## 2026-09-27 Phase 34：开发集暂定语义评分

- `grade_locomo.py` 从三个原始 JSONL 生成隐藏组别的 55 条非标准拒答清单；125 条完全一致的明确拒答按固定规则判分，原始模型输出未改写。
- 当前 AI 单评审逐条标注 55 条，合并 180 条暂定结果：有答案题 A 0/50、B 17/50、C0 2/50 严格正确；类别 5 正确拒答 A 10/10、B 7/10、C0 10/10。
- 发现 3 条 B 部分正确题的 gold 关键事实不在文本证据中，另有慈善跑题 gold 的周日与原始 turn 的周六冲突。已在 `docs/reports/2026-09-27-locomo-development-grading.md` 单列。
- 评分工具与现有评测回归 6/6；独立人工复评尚未完成，E0 不能宣称最终人工准确率。

## 2026-09-27 Phase 35：开发集检索候选与 Spark 验证

- 离线 232 题、309 条 gold evidence：固定建库时钟后的 C0 为 58/309=18.8%，V1 为 140/309=45.3%，V2 为 142/309=46.0%；按预设选择规则 V2 入选。
- 两次独立重跑的逐题 Top 8 完全一致。起初 C0 命中数波动，原因是逐条审核 `updated_at` 跨秒；给同分搜索补稳定 key，并在离线建库时冻结测试时钟。
- V2 初版说话人加权 1.0 压过事件词，定向测试失败；降低为 0.25 软加权，测试锁定。
- V2 真实 Agent Loop + Spark 50/50 完成，0 运行错误；gold evidence 注入 33/78，C0 pilot 为 15/78。C1 暂定严格正确 1/50、部分正确 9/50；C0 为 2/50、部分 2/50。召回提升不等于严格正确率提升。
- 最终相关回归 22/22，修改模块 AST 语法通过，`git diff --check` 通过；详情见 `docs/reports/2026-09-27-locomo-retrieval-candidate.md`。C1 目前是评测器注入的候选排名，尚未替换生产检索。正式留出集未运行。

## 2026-09-27 Phase 36：正式留出集运行器审计

- 冻结 8 段留出对话的 100 题 manifest，每类 20 题；每题 A/B/C0/C1 各重复 3 次，共 1200 条计划。manifest SHA-256 为 `d48e6731db336f75b06edb79302b6a4ccdbd0e69ccb186eb04c9331792c18fb7`。
- 原审计只检查最后一次模型请求：若较早请求超预算而最后请求正常，会错误地将该运行记为合格。现逐请求保存 SHA-256、估算 token 和预算状态；最终请求仍单独记录 gold/retrieved evidence ID。
- 原运行器在预算超限后写一行即终止，破坏 1200 条固定分母。现将超预算标记为该运行错误并继续；Agent 发请求后抛错时也保留请求审计。
- 合成模型全量模拟写出 1200/1200 条，故意注入 1 次异常仍完整保留；相关 pytest 13/13。模拟不代表 Spark 答题质量。
- 补充安全续跑：只接受与冻结配置完全相同、且逐行严格符合预定顺序的已有 JSONL；前 50 行续跑模拟只补写后 1150 行，配置不同或行顺序被改会拒绝。扩大相关测试后 23/23。
- 无法安排第二位评分者；E0 改为“单评审完成，协议偏离”，不计算评分者一致性。模型文件 SHA-256 已核对为预注册值 `ADFCFA19A4ED6A5985DA8BF565FE15F8E1A7E131D79BAE2D19D48D1C40109428`，正式留出集现可启动。

## 2026-09-27 Phase 36：真实留出集与自动初评

- 已完成 100 题 × A/B/C0/C1 × 3 次 = 1200/1200 条真实 Spark 运行；四组各 300。0 运行错误、0 估算超预算；B 的 300 次 gold evidence 均完整注入。请求字段扫描未发现 `gold_answer`、`adversarial_answer` 注入；两次多请求运行均保留逐请求审计。
- 无法安排第二位评分者，因此采用明确拒答规则 + 同模型 Spark 自动语义初评，保留原始 judge 响应和错误；评分解析失败 0。结论仅称自动初评，不称独立人工准确率。
- 有答案题自动初评严格正确：A 0/240、B 85/240 (35.4%)、C0 3/240 (1.3%)、C1 11/240 (4.6%)。C1 Gold Evidence Recall@8 为 162/405 (40.0%)，高于 C0 的 51/405 (12.6%)，但未达预设 80%；B 也未达预设 50% 正确率。
- 类别 5 正确拒答：A/B/C0 各 60/60，C1 为 59/60。C1 错误样本将 Sam 的饮食事实归给 Evan。自动评分抽查见模糊 gold 与来源文本不一致的边界，准确率存在未量化误差。
- 新增 `grade_locomo_formal.py`（盲组别、规则加模型初评、前缀续评）和 `summarize_locomo_formal.py`（按题配对、按 conversation bootstrap）及回归测试。完整数据、门槛、错误漏斗和限制见 `docs/reports/2026-09-27-locomo-holdout-automatic-evaluation.md`。
- 过程错误：报告第一次补丁目标目录路径写错，未创建文件；按实际工作区路径重试成功，原始实验数据未改动。

## 2026-09-28 Phase 38：B 组逐题错误审计

- 用户要求继续上一轮的“证据已到达却答错”审计。本阶段只读冻结的留出集答题结果，单独输出逐题诊断和汇总；不改检索、Prompt 或既有原始评分。
- 现有 80 道有答案题每题有 3 次 B 回答，原始请求、gold evidence ID、自动初评理由均已留存。审计需先判断文本证据是否支持 gold，再归因回答错误，并明确同模型 AI 审计的不确定性。
- 审计入口已在真实数据上核对 80 题、135 条去重后的 gold evidence。首次合成测试只构造 960 行，未满足冻结运行器的 1200 行前置条件；补齐类别 5 的 240 行测试数据后重测。
- 第一次真实审计尝试遇到本地 Spark 服务离线：前 15 行均为连接错误，随即停止运行并保留这份失败日志。启动脚本包含杀进程命令，改为直接启动模型服务可执行文件；审计器也改成连接错误立即抛出，避免把环境故障误记为 80 题审计结果。
- B 组 80/80 题审计完成。AI 初判 24 条来源冲突；当前 Agent 逐条核对后为 17 支持、5 文本证据不足、1 仅能推断、1 明确冲突。另 56 题未同等级逐条来源核查，因此不推断总体来源充分率。
- 240 次 B 回答原自动初评为 85 正确、12 部分、143 错误；其中 127 次完全一致拒答。16 次非规则错误集中在 6 题，4 道相对日期题占 11 次；另外 3 次题目文本证据不支持 asthma，2 次感谢便条的收件人/形式有争议。自动评分理由自身也误读相对日期，但这些时间题的错答标签经核查仍成立。
- 6 条 AI 诊断分类超出枚举。温度 0 重复提示没有稳定修复，改为保留原始分类词并规范为 `other/uncertain`；首次输出与失败重试输出均留存。修复版 80/80 可解析、0 审计错误。
- 交付 `docs/reports/2026-09-28-locomo-oracle-error-audit.md`、逐题 JSONL、24 条来源修订 CSV 和 Obsidian 面试笔记 31。原始正式运行与评分文件未改写。

## 2026-09-28 Phase 39：开发集相对时间提示候选

- 预先冻结静态提示和接受门槛：时间题 28、其他有答案题 22、类别 5 为 10。仅在 `conv-26/30` 运行新条件 `oracle_temporal_prompt`，不改变 oracle 证据或生产 Agent。
- 候选 60/60 次 Spark 调用完成，0 运行错误、每题 evidence 完整注入；与旧 B 组 60 题逐项配对一致。
- 统一自动评分 120 行写完，但 `conv-30/Q8` 旧 B 回答的 judge JSON 解析失败。核对原文：1 月 29 日说 `yesterday`，gold 为 1 月 28 日，旧 B 答 1 月 29 日确实错误。用已保存的开发集单评审标签只补这 1 行，显式标记来源；原 120 行评分文件保留。
- 类别 5 有 1 条模型评分为 `partial`，按预先固定的二元拒答口径改为 `wrong`；原标签和修复版均保留。最终自动初评：时间题严格正确 10/28 → 12/28（预设至少 +5，实际 +2）；其他有答案题 11/22 → 13/22；类别 5 正确拒答 8/10 → 8/10；平均模型 token 721.93 → 783.07（+8.47%）。
- 逐条来源核查发现 5 条评分争议。只修这 5 条会让时间题差值变为 +5，但属于看过结果后的同一 Agent 裁决，不能视为独立复评或可靠过门槛。报告保留自动初评和来源核查两种口径；不将候选提示加入生产。
- 本轮未采集最终模型请求，因此预设的 0 上下文估算超预算门槛无法验证，不能写成通过。已暴露的 8 段留出集只用于错误诊断；新提示的未见表现需新的对话级隔离数据。
- 交付 `docs/reports/2026-09-28-locomo-temporal-prompt-development.md`、原始/修复评分与逐条争议 CSV。下一步先在开发集建立可复核的“发言时间 → 相对词 → 事件时间 → 答案时间”记录和评分，再决定是否测试新候选。

## 2026-09-28 Phase 40：时间来源与评分审计

- 固定 LoCoMo 数据 SHA-256，重新读取 28 道开发集时间题的证据与两组回答；生成 28 条结构化审计结果，记录发言时间、相对词、来源可支持时间、gold 状态、原自动标签及答案原文。
- 来源支持：8 道可精确到日、9 道周/月、3 道持续时间、7 道仅有上界或当前状态、1 道文本不足。gold 状态的单 Agent 标注为 19 条匹配、3 条过精确、5 条无法从文本推出、1 条冲突。
- `conv-26/Q5` 的来源 `last Saturday` 推得 2023-05-20，gold 却写周日 2023-05-21；排除该 gold 冲突后，7 道精确日期题按事件日复核为旧 B 1/7、候选 3/7。此日期子集不同于 28 题整题语义评分，且属后验单人核查，不改变 Phase 39 未上线决策。
- 首次审计因来源句首 `Yesterday` 大写而停止，未写出文件；修复为大小写归一并加测试。加上固定数据哈希、来源词、答案引句、gold 日期校验，防止标注静默漂移。
- 交付 `audit_locomo_temporal.py`、来源标注、逐题 JSONL、汇总报告和 Obsidian 面试笔记 33。相关 pytest 10/10；仍需给其余 20 题定义粒度感知的评分规则和独立复评。

## 2026-09-28 Phase 41：非精确日期题的粒度审计

- 冻结后验来源一致性口径，区分来源支持、合理拒答、相对词未锚定、过度精确、与来源矛盾和有证据却拒答；覆盖 Phase 40 剩余 20 题、旧 B 与候选共 40 条答案。
- 单 Agent 逐条标注时间主张、原答案逐字引句、状态和理由；脚本核对 20 个唯一题键、两组配对、引句、拒答规则及 Phase 40 来源审计 SHA-256。原始自动评分文件未改写。
- 后验状态计数：旧 B `grounded` 3、`contradicted` 8、`overprecise` 5；候选分别为 9、2、5。两组合理拒答各 2、未锚定相对词各 1、有证据却拒答各 1；不把状态计数换算成 20 题准确率或合并到 Phase 39 接受门槛。
- 交付口径、20 条配对逐题输出、汇总报告与 Obsidian 面试笔记 34。仍无独立复评；下一次候选性能评估需新的整段对话隔离数据和逐请求预算审计。

## 2026-09-28 Phase 42：中文多轮隔离场景实机对照

- LoCoMo 10 段对话均已用于开发/诊断，新建 4 段中文对话、20 题，运行前固定场景 SHA-256、B/T 唯一变量、逐请求审计和 +3/16 质量门槛。人工合成场景不作为公开基准泛化。
- 预运行测试抓到未知时间题只有 3 道而计划写 4 道；模型尚未运行，修正第 20 题并重新固定哈希。预运行相关测试 12/12。
- 本地 Spark 模型文件 SHA-256 与既有正式运行一致；40/40 次真实 Agent 调用完成，0 运行错误、0 证据缺失、0 答案字段泄漏、0 估算超预算，最大请求估算 2886/6000 token。
- 单 Agent 逐题来源评分：16 道有答案题严格正确 B 5、T 7（净增 2，未达 +3）；4 道未知确切时间题两组均正确拒答；平均模型 token 636.5 → 696（+9.35%）。两道改善都在同一段对话；保留逐题引句和理由。
- 候选未过预设质量门槛，不改生产 Agent。交付 `docs/reports/2026-09-28-chinese-temporal-isolated-evaluation.md`、原始逐请求 JSONL、冻结配置、单人评分、汇总与 Obsidian 笔记 35。
- 执行后审计发现协议写每段 3 个 session，但团队场景只有 2 个；保留原协议文字，明确报告偏差。逐请求长期记忆消息的证据 ID 也已与本题 evidence ID 逐条对照，0 混入或缺失。

## 2026-09-28 Phase 43：自动记忆候选与人工审核

- 接入 `memory_writer.extract`：仅对正常完成、有 owner 的单句显式长期偏好创建候选；保存原话、run/session 来源，过滤明显临时表达与敏感字段。
- 候选保留 pending；新增按 owner 列表、已批准内容检查和 Web 审核入口。批准后才可跨会话召回；拒绝、其他 owner 和其他 session 不泄漏。
- Python 定向测试已通过；前端默认构建在现有 `web/dist/assets` 遇到 `EPERM`，改到系统临时输出目录后 `tsc` 与 Vite 构建通过，未清理或覆盖旧发布文件。
- 完整工具/任务结果提取和 LoCoMo D 组未完成，不能把这一切片称为通用自动记忆。
- 扩展回归 33 项通过、2 项旧脚本 pytest fixture 收集错误（`test_stream_text_deltas(monkey_records)`、`test_http_smoke(token)`）；这两项不属于本轮功能回归通过数。
- 安全复核发现匿名调试用户为共享名称；匿名运行不读写长期 Memory，审核 API 强制真实登录，避免跨匿名请求共享记忆。
- 修正认证测试桩兼容后，最终定向与 Agent Loop 回归 42/42 通过，另有第三方 TestClient 弃用警告 1 条；`git diff --check` 通过。

## 2026-09-28 Phase 44：明确用户事实与开发实验

- 扩展“请记住：...”明确事实候选，保留原话与 run/session 来源；敏感和临时信息继续过滤。新增已保存记忆列表、按 owner 软删除及前端“待审核/已保存”视图。
- 真实 Spark 新建 6 条中文合成场景，18 次 Agent run；6/6 候选、6/6 审核、B0 0 注入。逐条语义核查：5 道可回答题 B0 0/5、M1 5/5；未知手机题两组均拒答。
- 首跑未知题误注入茶偏好，定位为中文单字检索命中“我”；加查询停用词和空查询区分后，复跑 5/5 相关注入、未知题 0 误注入，最大 Context 1375/6000。复跑使用同一开发集，不报未见成绩。
- 字符串命中把 B0 的 VS Code 泛泛推荐误算正确；报告保留自动字段并用回答原文复核为错误。`Measure-Object -Property` 首次传入哈希表达式报参数类型错误，改为 `ForEach-Object` 取数值后计算；原始结果未改写。
- 详见 `docs/reports/2026-09-28-memory-writer-development-evaluation.md` 与 Obsidian 笔记 37。工具 trace 预览和未填充 evidence 不满足跨会话事实写入条件，LoCoMo D 仍待设计。
- 最终受影响的记忆、检索、Context、Agent Loop 和恢复回归 49/49 通过；TypeScript/Vite 临时目录构建通过；`git diff --check` 通过。第三方 TestClient 有 1 条弃用警告。

## 2026-09-28 Phase 45：循环稳定性文章研究启动

- 已完整读取用户提供的循环稳定性文章。核心判断是“动作重复只是预警，状态长期无进展才是循环”，治理需要错误分流、状态写回、Replan、熔断/人工接管和预算止损。
- 已将文章事实与当前 Harness 的初步映射写入 `findings.md`；首次追加补丁因标题字符不匹配被拒绝，未改动原记录，随后用稳定末尾文本成功追加。
- 待完成：核对 `agent_loop.py`、状态/事件/预算/恢复模块和测试的真实实现；新增方案文档与 Obsidian 笔记；用静态检查和相关回归验证文档/计划修改。
- 代码核对完成：确认现有 exact-repeat、动作 guard、预算收口、Replan 去重、ToolObservation 错误字段、RunState checkpoint 和 RunEvent/trace 边界；确认尚无统一 ProgressSignal 或语义状态差分。
- 方案完成：新增 `docs/plans/2026-09-28-loop-stability-harness-plan.md`，按 P0/P1/P2 设计 ProgressSignal、错误分流、PlanStep/Replan 约束、事件/Trace 和固定轨迹评测。
- 笔记完成：新增 `docs/obsidian/38-Agent循环稳定性与Harness治理实践.md`，用人话解释文章、映射当前 Harness、给出回归场景和面试表达；本轮未修改业务代码。
- 核验完成：新文件存在且可读；`git diff --check` 通过，仅有现有 CRLF/全局 ignore 权限警告；阶段状态收束为 complete。

## 2026-09-28 Phase 46：文件动作证据与 D-proxy 开发实验

- 写文件工具成功后从真实文件获取工作根、相对路径和 SHA-256；Agent Loop 将结构化动作证据写入观察、trace 与有限 checkpoint 快照。任务正常结束时再次验哈希才提出 owner 私有 project 候选；批准后跨 session 召回，同 owner/工作根之外不可见，文件内容改变即失效。失败、重放、过大文件和无来源自然语言不能形成记忆。
- 回归查出 Memory 审核把候选 `source_ref` 覆盖成候选 ID，批准后无法追溯原始动作或 `dia_id`。修复为保留原来源、将审核编号放到 metadata；更新存储、文件效果与 LoCoMo 断言。
- 冻结仅 `conv-26/30` 的 D-proxy 规则，按时间顺序从第一人称原句形成候选、固定规则审核，QA 不进入建库。预试 12/12、完整 A/D 配对 120/120 次真实 Spark 回答完成，0 运行错误、0 估算超预算。每段批准 57 条句级记忆；78 个 gold 来源中 27 个 turn 被选、9 个检索并注入。
- 同模型初评后逐一复核有答案题的所有非错标签，纠正 3 条明显误判；A 0/50，D 1/50，有答案严格正确仅增 2 个百分点，远低于预设 +10；类别 5 两组均 10/10 拒答。D 平均模型 token 1010.8、A 530，增 90.7%；D-proxy 不进入生产。原始评分和纠正记录分开保存。
- 临时 LoCoMo 副本被清理，普通 HTTPS 因本机认证失败；用 Git clone 取官方 commit，核对固定 SHA-256，数据副本保存在 `data/eval_scenarios/locomo10.json`。首轮广域回归 87 通过、2 个旧脚本 fixture 收集错误；定向评测/记忆 29/29 通过。详细报告见 `docs/reports/2026-09-28-locomo-d-chronological-development.md`，面试笔记见 Obsidian 38。
- 最终相关 Python 回归 81/81 通过，TypeScript/Vite 临时输出目录构建通过，`git diff --check` 无空白错误；后端重启为 PID 32824，`http://127.0.0.1:8000/health` 与前端 `http://127.0.0.1:5175/` 均返回 200。第三方 TestClient 仍有 1 条弃用警告。

## 2026-09-28 Phase 46 实机验收复盘

- 用户完成了偏好候选和文件写入流程，四条 Memory 记录仍为 pending，active Memory 为 0；因此回答来自当前会话历史或 Agent 工具读取，不能算长期记忆验收通过。
- “文件内容已被外部修改”没有执行文件写入，文件 SHA-256 未变化；后续必须真实编辑 `notes/面试验收.md`，再检查 Trace 的 `memory` section 是否排除旧哈希记忆。
- “alice 最近创建了什么笔记”仍是 Alice 当前账号，未完成 Bob 隔离测试；“先不要直接执行”只让 Agent 请求更具体的修改内容，没有产生 paused checkpoint。以上三项标记为未完成，不虚报通过。
- 实机点击“查看运行记录”确认前端鉴权缺陷：普通 `<a>` 新标签页没有 `Authorization`，后端正确返回 401。新增 `fetchTrace()`，改为带 token 的请求并在当前气泡展开详情；后端鉴权保持不变。前端 TypeScript/Vite 构建通过。
- 实机测试时发现模型服务未启动：后端 `8000/health` 正常但 `8080/v1/models` 无响应。启动 `E:\\Ollama\\start-spark.bat` 后，模型发现接口和真实聊天 smoke test 均通过；记录为 ISSUE-052。后续启动顺序应先启动模型，再启动/使用 Agent。

## 2026-09-28 Phase 47：Trace 上下文可观测性修复

- 实机运行记录缺少 `memory` section；核对数据库确认 Alice 已有 active Memory，根因是 `tracer.py` 没有持久化 Agent 返回的 `context_packs`。
- 新增 `traces.context_json` 兼容迁移，Trace 只保存 stage、section、token、截断、消息数量和压缩动作，不保存完整 Prompt 或 Memory 正文；旧数据库无需重建。
- 新增回归测试覆盖 Memory section 和敏感正文不落盘；`test_run_events.py` 12/12 通过。后端已重启。
- 实机新 Trace `t20260928180849d935` 已出现 `memory` section（74 tokens、1 条消息、未截断），证明 Memory 已进入 Prompt；当前仍是原 session，跨会话召回待新建 session 验收。

## 2026-09-28 Phase 48：修复新建会话状态竞争

- 定位前端 `newChat()` 与自动恢复最近会话的 `useEffect` 竞争：`currentId=null` 会被立即恢复为 localStorage 中的旧 session。
- 新增 `keepNewChatEmpty` 抑制标记，保留手动选择已有会话的恢复行为；TypeScript/Vite 构建通过，39 个模块转换。
- 实机验证完成：Trace `t20260928182459470b` 使用新 session `s20260928182459464`，`history.message_count=0`、`memory=74 tokens`，跨会话 Memory 召回成功；新建会话状态竞争问题验收通过。

## 2026-09-28 Phase 49：上下文超限压缩验收

- 运行超长单条历史、工具结果优先级裁剪、真实 assistant/tool 消息链和 Agent Loop 集成四类测试；上下文专项 26/26、Runtime/Agent 集成 49/49 全部通过。
- 验收确认：超长最新消息不会让 history 为空；系统规则、当前目标、最新失败和路径证据优先保留；旧成功正文先压缩；Memory 独立计量并按整条记忆裁剪；每个 ContextPack 不超过总预算。
- 期间发现测试把预算类别写死为 6，实际契约已包含 memory 共 7 类；已改为读取 `BUDGET_CATEGORIES`，记录为 ISSUE-055。

## 2026-09-28 Phase 50：Tool Runtime Slice B-E 完成

- Slice B：新增 `ToolError` 和 `ToolObservation.error`；Runtime 执行 JSON/Schema 基础校验、脱敏错误、输出 token 上限和 Adapter 异常分类。旧 legacy 错误文本保持兼容。
- Slice C：strict 写工具在 Adapter 前生成审批请求；checkpoint 保存 pending action、approval ID、动作指纹和 operation ID。允许后直接执行原动作，拒绝后底层 Adapter 调用次数为 0。
- Slice D：Runtime 按 stable operation ID 使用统一 transient retry budget；写/外部动作超时进入 unknown，operation ledger 和 RunState 保留待确认状态。线程超时的“只能停止等待、不能保证取消”已写入方案和笔记。
- Slice E：同轮 read + auto approval + 无已知依赖动作接入 `execute_many()` 并行路径；写、外部、审批和不确定依赖保持串行。
- 新增/扩展 `test_tool_runtime.py`：12/12；关键定向 pytest：43/43；循环 A 组 116/116；流式 57/57；Capability 7/7；Approval 5/5；工具场景 8/8；Checkpoint 2/2；Effect Recovery 1/1。
- Windows 测试启动器一次返回 `CreateProcessAsUserW` 找不到文件，改用备用 shell 后测试正常；没有代码失败。输出上限测试首次把 2-token 标记长度算漏，已修正为硬上限优先并复跑通过。
- 文档已更新：`docs/plans/2026-09-28-loop-stability-harness-plan.md` 状态改为 implemented；Obsidian 笔记补入 B-E 实现复盘、问题问答和边界。下一个模块仍是 ProgressSignal/循环决策事件，不把 Tool Runtime 当成循环稳定性全部完成。

## 2026-09-28 Phase 50：上下文方案完成度重新审计

- 重新对照上下文优化方案、Agent Loop 具体修改方案、PromptContextPack 笔记和实际代码。
- 纠正状态口径：M02 第一版 ContextPack、分段预算、基础裁剪和 Trace 已完成；稳定历史摘要、单一预算事实源、精确 tokenizer、完整 Task Ledger、通用 Memory Writer、RAG 和真实模型质量评测仍未完成或仅部分完成。
- 新增 `docs/reports/2026-09-28-context-plan-status-audit.md`，并在原方案顶部标注“整份方案未完成”；记录为 ISSUE-056。
## 2026-09-28 Phase 51：ContextPolicy 与 ContextValidator 第一版

- 新增 `context_policy.py`，提供 3k/4k/6k 策略档位、输出预留、安全余量、有效硬上限和压力级别。
- `PromptContextBuilder` 支持注入策略；默认 `legacy` 保持兼容，显式配置档位后按有效输入额度裁剪。
- 新增 `ContextValidator`，校验必需 system/goal 段、总量一致性、硬上限、assistant/tool 配对和必要证据。
- Agent Loop 的每个 context pack trace 增加脱敏的 `validation` 与 `policy` 摘要。
- 新增 `test_context_policy.py` 25/25；`test_prompt_context.py` 26/26、`test_runtime_context.py` 49/49 保持通过。
- 未完成项：滚动 summary、统一 RuntimeContext 预算事实源、精确 tokenizer、真实 Spark A/B 和故障注入。
## 2026-09-28 Phase 52：稳定摘要与 summary ContextSection 第一版

- 新增 `context_summary.py`：按移动窗口触发确定性摘要，记录 `version/source/covered_messages/updated_at/fallback`。
- 摘要裁剪采用头部与尾部保留，避免只保留开头导致旧事实和最近结论一起丢失。
- `PromptContextPack` 新增独立 `summary` section；`BudgetLedger` 新增 `summary` 类别并写入分段估算。
- Agent Loop 在历史超过窗口时自动注入摘要；Trace 保留摘要 section 的 token 和消息数量，不保存完整敏感正文。
- 新增 `test_context_summary.py` 12/12；上下文 26/26、运行时 49/49、Trace 10 passed。
- 未完成项：跨请求持久化摘要、增量摘要合并、模型摘要质量评测和统一 RuntimeContext 预算事实源。
## 2026-09-28 Phase 53：RuntimeContext 与 BudgetLedger 兼容式统一

- `RuntimeContext` 新增 `attach_budget()`、`budget` 和 `sync_budget()`；运行期绑定同一个 `BudgetLedger`，旧的字典字段只作为序列化快照。
- `record_budget()` 绑定账本后改为委托 Ledger，避免父对象再独立累计 token。
- Agent Loop 创建并绑定 RuntimeContext，run 结果增加 `runtime_context` 预算快照。
- 新增回归覆盖绑定身份、唯一累计和事件同步；`test_runtime_context.py` 52/52。
- 边界：子上下文仍是后续父子预算聚合模块；当前不宣称多 Agent 预算治理完成。

## 2026-09-28 Phase 54：ProgressSignal 与 loop_decision P0

- 新增 `schemas/progress.py`：动作参数规范化、稳定指纹、结构化 observation digest、语义状态快照、状态差分、`ProgressSignal`、`ProgressTracker` 和 `loop_decision()`。
- `_drive()` 现在统一覆盖串行工具、只读并行、审批恢复和 checkpoint replay；每个动作写入有界 progress signal，并发出 `progress_evaluated` / `loop_decision` 标准事件，同时保持旧 SSE/legacy callback 映射。
- 进度分类明确区分 `progress`、`repeat_with_progress`、`retryable_failure`、`no_progress`、`oscillation` 和 `checkpoint_replay`；exact-repeat 仍保留为最后保险，只在上一次确有进展时放行一次额外观察。
- 文档已同步：循环稳定性方案第 14 节、Obsidian 第 38 篇 P0 复盘、`findings.md` Phase 54。
- 验证：`test_progress.py` 6/6；`test_run_events.py` 12/12；`test_tool_runtime.py` 12/12；循环/状态/Checkpoint/恢复定向回归 80/80；`git diff --check` 通过。
- 尚存边界：PlanStep 完成标准与 Replan 无效路径约束、Trace 统计查询和五类离线轨迹阈值校准尚未实施，下一模块为 P1。
- 全量 `pytest -q`：207 passed、3 failed、2 errors；失败为既有 `test_memory.py::test_http_smoke` 缺少 `token` fixture、`test_stream.py::test_stream_text_deltas` 缺少 `monkey_records` fixture，以及认证测试数据库已有邀请码/用户状态造成的 3 个污染失败；没有出现本轮 ProgressSignal/Tool Runtime 定向回归失败。
## 2026-09-28 Phase 55：滚动摘要跨请求持久化

- `session_store.py` 新增 `session_summaries` 表、`save_summary()` 和 `load_summary()`，并在清理会话时同步删除摘要。
- `main.py` 每次请求读取已有摘要传给 Agent Loop，`save_turn()` 在回合结束后保存最新摘要。
- Agent Loop 的 `history_summary` 记录在结果中，下一轮可继续注入 summary section。
- 新增 `test_session_summary.py`，验证摘要写入、读取和回合保存不覆盖版本元数据。
- 未完成项：按消息游标增量合并、摘要并发 CAS、模型摘要质量评测和故障注入。

## 2026-09-28 Phase 56：文档入口与状态口径整理

- 新增 `docs/README.md` 作为非 Obsidian 文档入口，按 plans/reports/obsidian/sources/guides 说明用途。
- 重整 `docs/obsidian/README.md` 和 `docs/obsidian/00-总览与学习地图.md`：增加五类权威来源、当前完成度摘要、推荐阅读顺序和主题分组。
- 给目标方案、状态审计、Context 实践、Memory 实践和两个旧的 10 号综合笔记补充文档定位，明确设计、实现证据和当前状态的边界。
- 更新状态审计的后续路线，区分已完成的第一版与仍待收口的增量摘要、父子预算、Task Ledger、通用 Memory Writer、RAG 和真实质量评测。
- 文档验收：Obsidian 双链解析 `WIKI_LINKS_OK`；关键文档 UTF-8 可读；`git diff --check` 无空白错误。未运行业务测试，本轮没有修改业务代码。

## 2026-09-28 Phase 57：M02 上下文收口第一切片

- `context_summary.py` 新增 `covered_message_id`：有消息 ID 时只合并上次摘要游标之后新淘汰的消息；没有新消息时保留原版本，避免重复摘要和版本膨胀。
- `session_store.py` 的摘要表增加 `covered_message_id` 兼容迁移；`load_history(..., include_ids=True)` 为 API 内部提供消息游标；`save_summary(..., expected_version=...)` 使用 SQLite `BEGIN IMMEDIATE` 做版本 CAS，旧请求不能覆盖新摘要。
- `main.py` 两条 Agent 接口都保留消息 ID；`agent_loop.run()` 返回 `history_summary_base_version`，回合保存时使用 CAS；Trace 的 ContextPack 增加 tokenizer backend/是否精确/回退原因元数据。
- `BudgetLedger.fork()` 和 `merge_child()` 提供局部子账本及一次性父账本汇总；`RuntimeContext.child()` 使用局部预算，新增 `merge_child_budget()`，不再深拷贝父账本的完整事件历史作为运行期事实源。
- `prompt_context.py` 新增可替换 `TokenizerAdapter`、`tokenizer_info()` 和 `tokenizer_error_stats()`；默认启发式估算保持兼容，可选 tiktoken 不可用时自动回退。
- 测试结果：ContextSummary 18/18、SessionSummary 通过、Runtime/Agent 58/58、PromptContext 26/26、RunEvent 10 passed、Loop A 116/116；AST 10 个修改模块通过，`git diff --check` 通过。
- 尚未完成：真实 Spark tokenizer 适配、摘要并发压力测试、父子预算在多 Agent Orchestrator 中的自动收口、3k/4k/6k 真实质量 A/B。

## 2026-09-28 Phase 58：真实 Spark 上下文策略实验与并发收口

- 对 `legacy`、`3k`、`4k`、`6k` 四种 ContextPolicy 做真实 Spark 开发集压力实验。每组 4 道固定事实题，16 次请求全部命中；3k/4k 触发 `history:truncate_latest`，6k/legacy 触发 `history:drop_oldest`，ContextValidator 全部通过。
- 实验边界已写入 `docs/reports/2026-09-28-context-policy-real-spark-evaluation.md`：样本小、事实线索重复、tokenizer 仍为 heuristic，不能据此宣称复杂任务泛化或整套 Context/Memory 完成。
- 新增 `docs/obsidian/39-M02真实Spark上下文策略实验.md`，记录实验设计、问题复盘、面试表达和下一步。
- 新增 `test_m02_context_closure.py`：8 路摘要 CAS 并发只有一个旧版本写入成功；父子局部预算合并后按 scope 保留上下文估算。测试通过。
- 定向回归：M02 closure 通过；ContextSummary 18/18；Runtime/Agent 58/58；ContextPolicy 25/25。下一阶段为复杂场景留出集、真实 tokenizer 校准和 M03 Task Ledger。

## 2026-09-28 Phase 59：Provider usage 可观测性补齐

- `model_client.chat()` 在保持 `tokens` 兼容字段的同时新增 `prompt_tokens`、`completion_tokens`、`total_tokens`，允许把本地估算与 provider usage 对齐。
- 新增 `test_model_client_usage.py`，模拟 usage 响应并验证兼容字段；真实 Spark smoke 返回 `prompt_tokens=22`、`completion_tokens=47`、`total_tokens=69`。
- 这不是精确 tokenizer 完成：当前只证明服务端返回 usage，尚未用长历史、代码、JSON 和工具链样本计算误差 P50/P95。
- 已运行 `eval_tokenizer_calibration.py`：6 个固定样本 usage 全部返回，估算误差 P50=4、P95=807、平均 137.5；长中文明显高估，结果写入 `data/eval_reports/tokenizer_calibration_spark.json` 和对应报告。
- 期间发现同一 apply_patch 中新增测试文件未落盘；拆分成单文件补丁后成功，现象和处理已记入 ISSUE-062。

## 2026-09-28 Phase 60：循环稳定性行为验证（完成）

- 用行为测试证明遇到场景时会采取对应动作：分页继续、瞬时错误有界重试、永久错误给 alternative、A-B-A 进入 replan、checkpoint replay 不重复执行、unknown 写结果暂停、连续无进展触发 replan。
- `_drive()` 已统一消费 `ProgressSignal.loop_decision` 的 `retry / alternative / replan / pause`，并把停止原因和事件写回 trace；不再只生成提示而不改变执行路径。
- `test_loop_stability_behavior.py`：8/8；基线 `test_progress.py` 6/6、`test_run_events.py` 10/10、`test_tool_runtime.py` 12/12 均通过。
- `ProgressTracker` 不再把 `action_ids_completed` 增长或首次 `effect_status` 初始化当成语义进展；`ToolRuntime.retry_budget_remaining()` 与 `alternative/replan/pause` 已接入执行路径，公开 `run()` 保留真实停止原因。
- 全量 `pytest -q`：222 passed、3 failed、2 errors；失败仍为既有认证数据库污染和项目自定义 fixture 缺失，未出现本轮循环稳定性测试失败。
- 尚存边界：PlanStep 完成标准、Replan 无效路径约束和生产阈值的离线轨迹校准仍属于 P1；下一阶段为 Phase 61。

## 2026-09-28 Phase 61：复杂 ContextPolicy 评测

- 新增 `data/eval_scenarios/context_policy_complex_v1.json`，固定长代码/JSON、失败重试、Plan/Replan、Checkpoint 暂停恢复、跨轮摘要五类场景。
- 新增 `eval_context_policy_complex.py` 和 `test_eval_context_policy_complex.py`；合成集 5 场景 × 6 策略共 30 条记录，比较旧完整上下文、字符裁剪、PromptContextPack、3k/4k/6k。
- 合成结果：旧完整上下文超限率 100%；字符裁剪证据保留率 40%；PromptContextPack 与 3k/4k/6k 超限率 0%、关键证据保留率 100%。
- 真实 Spark 复核 8 条：长代码/JSON 4/4 严格命中；跨轮摘要 0/4 严格命中，模型都答出 SQLite-CAS 但省略 `summary_version=3`。8/8 请求正常结束、ContextValidator 全通过。
- 评测暴露并修复 ISSUE-064：历史按单条 token 相加会因消息序列开销越过硬上限；现在按完整候选消息序列估算，最终档位严格不超限。
- 评测暴露并修复 ISSUE-065：持久化摘要 dict 在未生成新摘要时被错误调用 `.to_dict()`；现在兼容摘要对象和 dict，真实 Spark 8/8 复核通过。
- 证据：`docs/reports/2026-09-28-context-policy-complex-evaluation.md`、`docs/obsidian/41-M02复杂ContextPolicy评测.md`。Phase 61 仍部分完成，provider usage 扩大校准和 M03 Task Ledger 未开始。
- tokenizer 校准补充：扩展为 9 条真实 Spark 样本，新增 ContextPack、assistant/tool 工具链和 Plan 步骤；9/9 有 provider usage，总体 P50=6、P95=807、平均 194.0。分类误差：ContextPack 657、工具链 237、Plan 27。结果只用于诊断，未修改 tokenizer 或生产阈值。

## 2026-09-28 Phase 63：Loop Stability P1（完成第一切片）

- 扩展兼容运行时 `Step`，持续保存 `acceptance_criteria`、`facts`、`evidence`、`errors`、`unresolved`、`retry_count`；`to_plan_step/from_plan_step` 和 checkpoint 同步保持字段。
- `_drive()` 把当前计划步骤传入工具动作；`ToolObservation` 的 facts/evidence 会回写当前步骤，失败会记录错误和 unresolved，retryable failure 会增加 retry_count。
- 计划输出兼容旧的字符串数组，并支持带 `acceptance_criteria` 的对象步骤；标准缺失时步骤为 `blocked`，不会伪装为 `done`。
- Reflection 把 missing/errors/evidence 写回失败或阻塞步骤；Replan prompt 携带失败信息，并过滤已完成、已失败以及仅增加“再次/重新”等措辞的等价路径。
- 新增 4 个行为测试，`test_loop_stability_behavior.py` 从 8/8 扩展为 12/12；与 Loop A 116/116、RunState 15/15、Progress 6/6、RunEvent 12/12、Tool Runtime 12/12 一起通过。
- 最终全量 `pytest -q`：229 passed、3 failed、2 errors；失败仍为认证数据库状态污染，错误仍为缺少项目自定义 `token`、`monkey_records` fixture，未出现 P1/P2 相关失败。
- 继续完成 Trace 统计切片：`trace_events` 结构化保存 `classification/decision`，`tracer.stats()` 和 `trace_cli.py stats` 可按进展分类、循环决策统计；`test_run_events.py` 更新为 13/13。
- 本轮仍不宣称完成生产阈值校准：验收标准采用确定性结构化匹配，失败路径采用保守目标归一化，跨进程 retry ledger 和轨迹回放留待后续。

## 2026-09-28 Phase 65：Loop Stability 固定轨迹回放

- 新增 `eval_loop_stability.py`：用结构化动作/观察回放分页进展、临时错误、永久错误、伪变化和 A-B-A 震荡五类轨迹。
- 新增 `test_eval_loop_stability.py`；5/5 轨迹命中预期分类，脚本可写入 `data/eval_reports/loop_stability_trajectory_v1.jsonl`。
- 结果明确写入 `threshold_calibration=not_claimed`：固定样本只证明分类行为，没有用来修改生产阈值；真实 trace 收集、误杀/漏放标注和阈值选择仍待后续。

## 2026-09-28 Phase 64：重写循环稳定性学习笔记

- 已确认用户反馈对应 `docs/obsidian/38-Agent循环稳定性与Harness治理实践.md`。
- 已读取真实契约和执行路径：`ToolAction`/`ToolObservation`、`ProgressSignal`、`PlanStep`/`ReflectionVerdict`、`ProgressTracker`、`_record_step_observation()`、`_record_progress_signal()`、`_drive()`。
- 当前动作：重排文档结构，增加具体死循环例子、字段表、函数表、ASCII 调用链、源码片段和“这段代码解决什么问题”的逐段解释。

- 已完成：在笔记开头增加可读入口，覆盖具体无进展循环、调用链、ToolAction/ToolObservation/ProgressSignal/PlanStep/ReflectionVerdict 字段设计、关键函数职责、源码片段、典型场景和实现边界；原有详细复盘保留。
- 文档校验：Markdown 代码围栏成对、关键字段和函数全部存在、`git diff --check` 通过。
- 行为验证：`python -X utf8 test_progress.py` 为 6 passed；`python -X utf8 test_loop_stability_behavior.py` 当前脚本入口为 8 passed。文件另有 4 个测试函数未接入其 `__main__` 入口，未把它们误报为本轮实测结果。

## 2026-09-28 Phase 66：M03 Task Ledger 第一切片

- 新增 `schemas/task.py` 的 `TaskLedger`、`LedgerEvidence`、`LedgerError` 契约，以及 `task_ledger.py` 的 `TaskLedgerController`。
- 账本支持目标、成功标准、约束、步骤依赖、证据、错误、下一动作、暂停/恢复和 JSON 快照；成功标准只按步骤 summary/facts/evidence 的确定性匹配判断。
- 新增 RunState 适配：可以从现有 checkpoint 状态生成账本，也可以把账本结论回写 RunState；本轮不替换 Agent Loop 主状态源。
- 验证：`test_task_ledger.py` 通过；`test_contracts.py` 40/40；`test_run_state.py` 8/8；AST 和 `git diff --check` 通过。
- 过程问题已记录：完成标准字段列表未展平导致类型错误；阻塞任务恢复后必须进入 `replan`，不能直接执行。详见 `docs/obsidian/42-M03TaskLedger第一切片.md`。

## 2026-09-28 Phase 67：Task Ledger 接入 Checkpoint/CAS

- `RunState` 新增可选 `task_ledger` 显式契约；旧 checkpoint 没有该字段时仍可从旧 steps/core_intent 兼容恢复。
- `TaskLedgerController.commit_to_checkpoint()` 将账本回写、步骤/status 同步和外层 `state_version` CAS 放在一次 checkpoint 提交中；账本内部版本和外层 CAS 版本职责分离。
- 新增 `test_task_ledger_checkpoint.py`：账本 round-trip、原子提交、双线程旧版本竞争；并发结果稳定为 1 committed + 1 conflict，胜者账本不会被旧 writer 覆盖。
- 验证：账本/Checkpoint 12/12；与 Contracts、RunState、Progress、RunEvent 回归合计 56 passed；AST 和 `git diff --check` 通过。
- 本轮问题已记录：第一切片只把账本放在 `budget_snapshot`，存在状态漂移风险；修复为显式 `RunState.task_ledger` 和单一 CAS 提交。详见 `docs/reports/2026-09-28-task-ledger-checkpoint-cas.md` 和 `docs/obsidian/43-M03TaskLedger与CheckpointCAS实践.md`。
- 尚未完成：独立 `task_ledger_events` 表、事件投影、自动冲突合并、Agent Loop 主路径默认接入和前端任务进度展示。

## 2026-09-28 Phase 68：Task Ledger 事件投影

- 补齐 `TaskLedgerEvent` 契约、`task_ledger_events` 表和 `load_task_ledger_events(after_event_id=...)` 增量读取；已有 `task_ledgers` 独立快照表作为查询投影保留。
- 事件 payload 只保存状态、下一动作、步骤状态以及证据/错误计数，不复制完整目标、工具正文或对话；正常生产写入仍走 `commit_to_checkpoint()`，避免双写漂移。
- checkpoint CAS、账本快照和事件插入共用同一 SQLite 事务；旧版本冲突时事件不会残留。
- 验证：Task Ledger/Checkpoint/Contracts/RunState 相关测试 23/23；AST 通过；标准 RunEvent/SSE 投影、Agent Loop 默认写入口、自动冲突重算和前端展示仍待后续。
- 期间发现事件类型判断漏查旧 `status` 导致 `IndexError`；补充 SQL 字段和 paused/resumed 回归后恢复通过，问题已记录在事件投影报告。

## 2026-09-28 Phase 70：Task Ledger 接入 Agent Loop 与标准事件

- `agent_loop.persist_checkpoint()` 在默认 checkpoint 路径中从当前兼容 `AgentState/Step` 生成 `RunState.task_ledger`，不再依赖调用方手动创建 controller。
- 运行启动时记录已有账本事件的最大 `event_id`；每次保存成功后只投影新增事件到 `EventSink.accept_task_ledger_event()`，生成 `task_ledger_changed` 标准事件，并保留 `type=task_ledger` legacy SSE。
- 新增 Agent Loop 行为回归：带 `session_id` 的请求能产生账本事件，payload 不含完整 goal；匿名 legacy 请求仍不落 checkpoint。
- 验证：Agent Loop/EventSink/Task Ledger/Checkpoint/Contracts 相关回归 39/39；扩展定向回归 58/58；AST 和 `git diff --check` 通过。
- 尚未完成：自动冲突重算、前端任务进度消费、controller 成为唯一 PlanStep 写入口。详见 `docs/reports/2026-09-28-task-ledger-agent-loop-events.md` 和 `docs/obsidian/45-M03TaskLedger接入AgentLoop与标准事件.md`。
- 详见 `docs/reports/2026-09-28-task-ledger-event-projection.md` 和 `docs/obsidian/44-M03TaskLedger事件投影实践.md`。

## 2026-09-28 Phase 69：Task Ledger 标准 RunEvent/SSE 映射

- schemas/event.py 新增 task_ledger_changed 标准事件类型。
- EventSink.accept_task_ledger_event() 将紧凑账本事件映射为标准 RunEvent；旧 emit 回调收到兼容的 task_ledger SSE 帧。
- 前端 StreamEvent 接受 task_ledger，Workspace 状态条可以显示账本状态；没有复制完整目标、工具正文或对话原文。
- 暂不默认修改 Agent Loop 的主写入口，避免 AgentState、RunState、TaskLedger 双写和事件重复；默认接入留给下一切片。
- 验证：RunEvent/Task Ledger/Checkpoint/Trace 相关 Python 回归 32 passed；TypeScript 通过；Vite 非破坏性构建到 web/dist-phase69 通过。
- 原 web/dist 构建清理已有 assets 目录时遇到 Windows EPERM；没有删除或覆盖原构建产物，改用新目录验证成功。
- 详见 docs/reports/2026-09-28-task-ledger-runevent-sse.md 和 docs/obsidian/45-M03TaskLedger标准RunEvent与SSE实践。
## 2026-09-28 最终验证

- 全量 pytest：238 passed、3 failed、2 errors。
- 3 个失败仍是 test_auth 的持久化邀请码/用户数据污染；2 个 error 是 test_memory.test_http_smoke 缺 token fixture、test_stream.test_stream_text_deltas 缺 monkey_records fixture。没有修改无关认证数据或测试基础设施。
- 本轮新增/触及功能的定向回归：32 passed；Python AST 11 个文件通过；git diff --check 通过。
- 前端 npx tsc --noEmit 通过，Vite 输出到 web/dist-phase69 通过；默认 web/dist 清理目录遇到 Windows EPERM，未删除原目录。

## 2026-09-28 Phase 70 补充：跨运行账本事件 cursor 回归

- 新增 `test_agent_run_resume_projects_only_incremental_task_ledger_events()`：第一次 Agent Loop 因目标含糊暂停并落 checkpoint，第二次携带文件名恢复同一 run。
- 第一次运行验证 `run_state.task_ledger` 存在，并产生一个 `created` 标准 `task_ledger_changed` 事件及一个 legacy `task_ledger` 帧。
- 第二次运行只收到 `created` 之后的新账本事件；标准事件的 `ledger_event_id` 均大于恢复前最大值，legacy 帧数量与标准事件一致，数据库 event id 无重复。
- `python -X utf8 -m pytest -q test_run_events.py`：17 passed。
- 这条回归确认 cursor 的边界是持久化 `task_ledger_events.event_id`，不是当前 trace 的 RunEvent sequence。Phase 70 的默认接入和恢复去重证据补齐；自动冲突重算、前端任务步骤展示和唯一写入口仍是后续工作。

## 2026-09-29 Task Ledger CAS 自动重算

- `persist_checkpoint()` 遇到 CAS 冲突时会重新加载最新 checkpoint，以最新账本为基线合并本轮 facts/evidence/errors/unresolved，最多重试两次。
- 重载后同步替换 `RunStateController.state`，并保留当前 worker 的活动 phase，修复 `WAITING_USER -> DONE` 非法迁移。
- 最新胜者已完成/失败、快照不存在或三次冲突仍未解决时，返回 `checkpoint_conflict`，停止当前旧 worker，不调用最终总结，也不覆盖数据库。
- 验证：一次冲突后重算成功、连续冲突安全停止、Task Ledger checkpoint、RunEvent 和 AST 检查通过；`test_run_events.py` + `test_task_ledger_checkpoint.py` 共 24 passed。
- 尚未完成：TaskLedgerController 唯一写入口和后台多 worker 调度。

## 2026-09-29 Phase 72：Task Ledger 前端步骤展示

- Workspace 消费 legacy `task_ledger` SSE 帧，显示任务状态、下一动作、步骤编号/状态、证据数和错误数。
- 新增会话级只读接口，刷新或切换会话时读取最新紧凑账本事件；接口只返回状态摘要和步骤状态，不返回 goal、facts、完整工具输出或对话正文。
- 新增存储查询回归，确认按 session 读取的账本事件 payload 不含 goal/facts。
- 验证：账本/Agent Loop 相关 Python 回归 66 passed；`npx tsc --noEmit` 通过；Vite 输出到 `web/dist-phase72` 通过。
- 尚未完成：TaskLedgerController 唯一写入口、后台多 worker 调度和前端更细的步骤详情交互。

## 2026-09-29 Phase 72 收尾验收

- 补充 `docs/obsidian/README.md` 索引，加入 `47-M03TaskLedger前端步骤展示`。
- Python AST 检查：5 个核心 Python 模块通过；`git diff --check` 通过。
- Task Ledger/Checkpoint/RunEvent/RunState/Contracts 定向回归：50 passed。
- 前端 `npx tsc --noEmit` 与 Vite 构建通过，输出到 `web/dist-phase73`。
- HTTP 验收：`GET /health`、`GET /openapi.json`、前端入口均返回 200；前端开发模块可访问。
- 浏览器自动化未完成：CUA 内核两次触发环境级 `apply deny-read ACLs`，无法建立浏览器控制会话；不能把本轮结果表述为截图级 UI 验收。
- 结论：Phase 72 的代码、接口和构建证据齐全；真实浏览器刷新/切换的可视化证据保留为环境恢复后的验收项。

## 2026-09-29 标准 Task Ledger 事件前端兼容

- 前端继续保留旧 `task_ledger` SSE，同时支持标准 `task_ledger_changed`，并从 `done.run_events` 读取最新账本状态。
- 验证：`web` 目录 `npx tsc --noEmit` 通过。
- 当前剩余：TaskLedgerController 唯一写入口、后台多 worker 调度和步骤详情交互。

## 2026-09-29 Phase 73：Task Ledger 运行时唯一写入口

- `task_ledger.py` 新增 `TaskLedgerController.from_runtime_state()` 和 `TaskLedgerRuntimeAdapter`；controller 保存结构化步骤，旧 `Step` 只作为兼容投影视图。
- Agent Loop 的计划创建、工具 observation、执行收口、反思和 replan 均接入适配器；facts/evidence/errors/unresolved/retry_count/tool_calls/reflection 通过 controller 更新。
- 旧 checkpoint 恢复仍可从 RunState steps/core_intent 适配；现有 SSE、Trace 和返回结构未改变。
- 定向验证：`test_task_ledger.py` 通过；Task Ledger/Checkpoint/RunEvent/RunState/Contracts `50 passed`；Agent Loop/循环稳定性 `31 passed`；Python AST 通过。
- 期间发现并修复一次类边界错误：适配器初始插入 controller 中段，导致 `pause/resume/commit` 可能归属错误；已移动到文件末尾并重新回归。
- Phase 73 完成边界：这是单 worker 运行时写入口收敛，不包含后台多 worker 所有权、租约调度和步骤详情编辑。

## 2026-09-29 Phase 73：TaskLedgerController 观察写入口

- 复用已有 `TaskLedgerRuntimeAdapter`，把串行、并行和审批恢复路径的工具观察统一写入 `TaskLedgerController.record_observation()`。
- 旧 `AgentState/Step` 只作为同步投影视图，保留原 prompt、Trace 和返回兼容性。
- 验证：账本测试通过，`test_run_state.py` 9 passed，RunEvent 12 passed，AST 和 `git diff --check` 通过。
- 尚未完成：步骤收口、反思/重规划写回和后台多 worker 调度。

## 2026-09-29 Phase 73 收尾：步骤收口与适配器初始化

- 步骤执行结束时由 `TaskLedgerRuntimeAdapter.record_step()` 一次性提交最终状态、摘要、未解决项和工具调用数；不再先写工具调用、再写 running、最后写终态，避免账本版本无意义增长。
- 计划生成成功、计划解析失败和降级单步路径都会立即初始化适配器，保证后续执行从第一步开始就有 controller 写入口。
- `rg` 检查确认正常适配器路径不再直接修改旧 `Step`；保留的直接写入只属于无适配器的旧 checkpoint 兼容分支，适配器同步旧 `Step` 只是可读投影。
- 验证：`test_task_ledger.py`、`test_run_state.py`（9 passed）、`test_run_events.py`（12 passed）、`test_task_ledger_checkpoint.py`、Python AST、`git diff --check` 全部通过。
- Phase 73 已完成。下一阶段边界是后台多 worker 的任务所有权、租约、取消和公平调度，不在本切片内提前引入。

## 2026-09-29 Phase 74-76：多 worker 所有权、heartbeat 与取消控制面

- 复用现有 `run_leases` 作为唯一 ownership 真相源；`save_checkpoint`、`save_task_ledger`、高风险 operation started/observation 支持 `lease_owner`，在 SQLite 写事务内检查 owner 和过期时间。
- `LeaseGuard` 的后台 heartbeat 已接入运行生命周期；heartbeat 会在长模型调用期间续租，接管后标记 `lost`，同步 pulse 和 checkpoint fence 共同阻止旧 worker 继续写回。
- 新增 `run_controls` 表和 `request_run_cancel/load_run_control/raise_if_cancelled`；Agent Loop 在动作、模型返回后的工具执行前和 checkpoint 边界消费取消请求。
- 新增 `GET /runs/{run_id}` 和 `POST /runs/{run_id}/cancel`，先通过 checkpoint.session_id + session owner 校验，响应只返回 task/status/phase/version/control/lease 摘要。
- 取消恢复路径在模型调用前停止，持久化为 `status=failed`、`pause_reason=cancelled`；已开始的底层模型/工具调用不能被 Python 强杀，返回后在安全边界收口。
- 新增回归覆盖：旧 worker fence、run control 幂等、heartbeat takeover、取消后不调用模型、API 跨账号隔离。
- 定向回归：核心阶段 56 passed；加入 `test_run_state.py` 的扩展回归共 60 passed；AST 通过。`test_agent_memory_e2e.py` 的 `tmp_path` fixture 仍受 Windows 临时目录 ACL 阻塞，记录为环境问题。
- 下一模块：worker supervisor、可恢复后台任务队列、抢占/重试和公平调度；不另造第二套 lease 真相源。

## 2026-09-29 Phase 74：租约续期脉冲与失效安全收口

- 新增 `LeaseGuard`，在动作循环和 checkpoint 前调用 `pulse()` 续租；续租失败抛出 `LeaseLostError`。
- Agent Loop 检测到租约失效后立即停止旧 worker，不再用旧状态覆盖 checkpoint，并返回 `stopped_by=checkpoint_conflict` 与 `checkpoint_conflict.kind=lease_lost`。
- 暂不启动独立后台 heartbeat：当前 `run()` 尚未把完整 worker 生命周期包进统一 `try/finally`，贸然起线程会在异常退出时留下持续续租的后台线程。真正 heartbeat 放到调度器切片统一治理。
- 验证：checkpoint/租约 2 passed，Task Ledger checkpoint 通过，RunState 9 passed，RunEvent 12 passed，Loop A 116 passed，AST 通过。
- Phase 74 完成边界：补齐单 worker 的续租检查和安全停止，不等同于后台多 worker 调度器。

## 2026-09-29 Phase 75：受控 worker heartbeat 生命周期

- `LeaseGuard` 增加后台 heartbeat、显式 `start/stop` 和失效错误记录；heartbeat 默认每 TTL 的三分之一续租，最长间隔 5 秒。
- `agent_loop.run()` 拆为 `_run_impl()` 加外层生命周期 wrapper，统一在正常返回和异常退出时停止 heartbeat；正常收口前也主动 stop，避免 release 与最后一次续租竞争。
- heartbeat 仍与动作边界 `pulse()` 叠加：后台线程负责长模型/长工具调用期间续租，动作边界负责尽快发现 owner 已丢失。
- 验证：LeaseGuard 脉冲与 heartbeat 生命周期测试通过；RunState 9 passed、RunEvent 12 passed、多进程恢复 2 passed、挂起恢复 2 passed、Agent Loop 2 passed、AST 通过。
- Phase 75 完成边界：补齐单进程 worker 的 heartbeat 生命周期；任务队列、取消、抢占和公平调度仍属于 supervisor 阶段。

## 2026-09-29 Phase 76：运行取消控制面收口

- 复用 `run_controls` 表和 `request_run_cancel()`，HTTP 层提供 `POST /runs/{run_id}/cancel`；先校验 checkpoint 所属 session 的 owner，再写入取消请求。
- Agent Loop 在动作、工具和 checkpoint 边界读取取消标记，设置 `stopped_by=cancelled`，不再发起后续模型/工具动作。
- 发现并修复重复取消路由：保留统一的 `_owned_run()` 权限边界和已有响应契约，避免 FastAPI 只命中第一个路由而产生两套行为。
- 验证：取消接口 2 passed，恢复 HTTP 1 passed，RunState 9 passed，AST 通过。
- Phase 76 完成边界：取消是协作控制面，不等同于强杀线程；正在执行的单次底层调用仍需返回到安全边界后才能停止。

## 2026-09-29 Phase 77：Agent 延迟 Trace 观测方案

- 抓取并核对小林笔记《线上 Agent 延迟明显升高时，如何通过 Trace 定位和优化》，整理出 TTFT、端到端耗时、P50/P95/P99、Span/关键路径、六类瓶颈和质量护栏。
- 复查当前代码：工具耗时、重试/unknown、预算、并行只读、RunEvent 和 ContextPack 已有；TTFT、queue wait、模型阶段 Span、分位数切片、父子 Span 和 Trace owner 隔离仍缺。
- 新增资料笔记：`docs/sources/2026-09-29-xiaolinnote-agent-latency-trace.md`。
- 新增实施方案：`docs/plans/2026-09-29-agent-latency-observability-plan.md`。
- 更新 `docs/README.md` 文档入口。
- 本阶段只整理资料与方案，没有修改运行时代码；现有工作区改动保持不变。

## 2026-09-29 Phase 78：单进程 Worker Supervisor 与推理入口接入

- 新增 `worker_supervisor.py`：有界 FIFO 队列、worker 状态、结果等待、排队取消和异常传播。
- `/ask`、`/agent`、`/agent/stream` 共用一个 supervisor，保留原有同步返回、SSE 帧和队列超时 429 契约。
- supervisor 只管理本进程执行槽，不复制 checkpoint、CAS、lease 或 run control；任务运行状态仍以 durable RunState 为准。
- 排队取消只取消尚未开始的本地 job；运行中的 Agent 仍通过 `POST /runs/{run_id}/cancel` 写 durable control，在模型/工具安全边界停止。
- 验证：supervisor 核心 3 passed，取消 HTTP 2 passed，恢复 HTTP 1 passed，流式回归 57 passed，RunState 9 passed，AST 通过。
- Phase 78 完成边界：单进程 FIFO supervisor 已接入；跨进程队列、优先级、公平调度和强制抢占仍待后续阶段。

## 2026-09-29 Phase 79：持久化 Worker 队列与任务接管

- `checkpoint_store.py` 新增 `worker_jobs` 和 `worker_job_events`，保存可重建的 `kind + payload`、状态、attempt、worker lease、取消审计、结果和错误摘要。
- `PersistentWorkerSupervisor` 通过原子 claim、heartbeat 续租和过期 lease 接管，支持进程重启后继续消费未完成任务。
- 运行中的取消仍采用 durable cancel 标记；接管 worker 在 handler 前检查取消，避免已取消任务再次执行；handler 返回后的 complete/fail 也尊重取消请求。队列不保存 Python callable，也不复制 RunState、Task Ledger 或上下文正文。
- 新增回归：FIFO claim、lease 过期接管、重启恢复、跨进程 claim 竞争、queued/running 取消审计、取消任务不调用 handler、结果等待、priority/owner 轮转和显式 retryable。
- 验证：`test_worker_supervisor.py` 3 passed；`test_persistent_worker_supervisor.py` 8 passed；Python AST 和 `git diff --check` 通过。
- 当前边界：持久化 supervisor 尚未替换 `/agent`、`/agent/stream`；异步 job API、owner 校验、事件 cursor、跨用户配额和 connector 级取消留给下一切片。

## 2026-09-29 Phase 80：持久化调度优先级、公平基础与显式重试

- `worker_jobs` 增加 `priority`；claim 使用“priority + 每 60 秒一档 aging”，同一有效优先级按持久化的 owner 最近领取时间轮转。
- 新增 `worker_job_owner_state`，保存 `last_claim_at` 和 `dispatch_count`，进程重启后不会丢失轮转游标。
- 新增 `RetryableWorkerError` 和 `retry_worker_job()`；只有显式可重试错误重新排队，超过 `max_attempts` 变成 failed，取消或 unknown effect 不会被普通重试掩盖。
- 新增 priority/owner round-robin、retryable handler、最大 attempt、`WorkerHandlerRegistry` 和 `payload_version` 路由回归；`test_persistent_worker_supervisor.py` `11 passed`，`test_worker_supervisor.py` `3 passed`，AST `3 passed`。
- 修复 `PersistentWorkerSupervisor` 使用 registry 时的 `resolved_handler` 构造错误；普通 callable 和 registry 两种入口均已验证。
- 当前边界：还没有 `/agent` durable job API、标准 RunEvent/SSE 投影、用户配额/权重公平和 connector cooperative cancellation。

### Phase 80 追加：冷启动迁移竞态修复

- 多 worker 首次启动同时执行 `init_db()` 时，发现重复 `ALTER TABLE` 会让一个 supervisor 线程退出；新增 `_add_column_if_missing()`，只忽略明确的 duplicate-column 竞态，其他数据库错误仍失败。
- 注册表、payload 版本和迁移竞态修复后的回归：持久化队列 11 passed，checkpoint 2 passed，内存 supervisor 3 passed，AST 和 `git diff --check` 通过。

### Phase 80 追加：durable Agent job HTTP 边界

- 新增 `POST /agent/jobs`，只持久化请求字段、`kind=agent`、owner/session 元数据和 priority；原 `/agent`、`/agent/stream` 同步协议保持不变。
- 新增 `GET /jobs/{job_id}`、`GET /jobs/{job_id}/events`、`POST /jobs/{job_id}/cancel`；查询、事件和取消都复用 job owner 隔离，状态接口不返回 payload 正文。
- durable handler 重建后继续复用 `_run_agent_request()`，结果仍进入现有 session、checkpoint 和 Trace，不复制另一套 Agent 状态。
- HTTP 回归：提交/完成/事件/跨 owner 查询和取消 `1 passed`；既有运行取消接口 `3 passed`。
- 当前边界：这是显式异步入口，不把同步 `/agent` 偷换成 job id；跨进程 SSE 恢复、标准 RunEvent 投影和 connector cooperative cancellation仍待完成。

## 2026-09-29 Phase 81：统一笔记的字段设计解释结构

- 升级 `docs/obsidian/99-Agent应用开发学习笔记模板.md`：增加“先看懂”、字段设计表、函数设计表、最小源码和效果说明。
- 整理 6 篇核心笔记：`15-PlanStep与ReflectionVerdict实践.md`、`16-PromptContextPack与上下文压缩实践.md`、`17-RunState与Checkpoint实践.md`、`20-CapabilityRegistry与ApprovalGate实践.md`、`26-长期Memory数据模型与检索实践.md`、`27-Memory审核与Context注入实践.md`。
- 每篇入口均补充：先讲问题、字段为什么存在、谁写/谁读、函数调用链、源码片段、大白话解释和修改后效果。
- 更新 `docs/obsidian/README.md`，将这套结构固定为后续笔记规范；原有详细实现记录和测试证据保留在各文档后半部分。
- 验收：6 篇核心笔记均包含字段设计、谁写/谁读、为什么需要、缺失后果、函数调用链、源码示例和效果说明；Markdown 代码围栏完整，`git diff --check` 通过。

## 2026-09-29 Phase 82 收口：事件元数据和游标边界

- 发现原始事件只把 `attempt/worker_id` 部分放在 payload：queued、完成和失败事件无法稳定表达“第几次尝试、哪个 worker 写入”。
- `checkpoint_store.py` 为 `worker_job_events` 增加独立 `attempt`、`worker_id` 列，并用 `_add_column_if_missing()` 兼容已存在的 SQLite 数据库。
- 所有生命周期写入点统一传入元数据：首次 queued 为 attempt 0；租约过期记录旧 worker/旧 attempt；reclaimed 记录新 worker/新 attempt；终态和 retry/cancel 记录当前执行者。
- `run_events.py` 投影时从结构化列读取元数据，并在 `RunEvent.payload` 中固定输出 `attempt`、`worker_id`、`job_id`、`source_event_id`、`job_event_type`、`created_at`。
- `/jobs/{job_id}/events` 拒绝负 `after_event_id`，空页也返回规范化 cursor；原始事件和标准投影继续同时返回，兼容已有客户端。
- 验证：`test_run_events.py` 15 passed；`test_persistent_worker_supervisor.py` 11 passed；`test_agent_jobs_http.py` 1 passed；`test_worker_job_http.py` 1 passed；`test_checkpoint_store.py` 2 passed；AST 与 `git diff --check` 通过。

## 2026-09-29 Phase 84：owner/session 配额与权重策略

- `checkpoint_store.py` 新增 `worker_job_policies`：按 `owner` 或 `session` 持久化 `weight`、`max_inflight`、`max_active`。
- 入队在同一 SQLite 写事务内检查 `max_inflight`；claim 在同一事务内过滤已达到 `max_active` 的 owner/session，避免并发下先检查后超限。
- 同优先级任务按 owner 的 `dispatch_count / weight` 选择；owner 未配置权重时，session policy 可作为公平身份，完全兼容没有 policy 的旧行为。
- `WorkerQuotaExceeded` 在 `POST /agent/jobs` 映射为 429，并返回紧凑的 `worker_quota_exceeded` 元数据，不返回任务正文。
- 验证：持久化 worker 回归 20 passed；HTTP job 回归 1 passed；checkpoint 回归 2 passed；ToolRuntime 回归 16 passed；AST 与 `git diff --check` 通过。
- 新增动态 burst 压力模型：每轮注入 priority=5 的高优先级任务，并把低任务等待时间推进 60 秒；低任务在第 6 个模拟服务窗口内被 claim，验证当前 priority gap=5 下的 aging 上界。
- 当前边界：这是可解释的 owner/session 配额和加权公平 primitive，不等于多租户生产级配额服务；真实生产流量的 P99 starvation、高优先级 burst 吞吐和具体 connector 查询/撤销协议仍待完成。

### Phase 84 复核补充

- 修复无 `owner_id`、仅有 `session_id` 的公平身份键：session policy 现在会共享持久化 `dispatch_count`，而不是按每个 job 分桶。
- 修复 claim 候选在配额过滤前固定截断 1000 条的问题；大量被 `max_active` 阻塞的任务不能再隐藏后面的可运行 owner。
- 新增大队列绕过配额阻塞回归；持续到达和动态 burst 用例合计后，持久化 worker 测试实际执行 `20 passed`。
- 本轮兼容回归：`test_checkpoint_store.py` 2 passed；`test_worker_supervisor.py` 3 passed；`test_agent_jobs_http.py` 1 passed；`test_worker_job_http.py` 1 passed；`test_recovery_http_e2e.py` 1 passed；AST 通过。

### Phase 84 connector 恢复协议切片

- 新增 `effect_recovery.py`：`EffectAdapter` 必须按稳定 `operation_id` 提供 `query()` 和 `revoke()`；`EffectRecoveryRegistry` 只保存进程内路由，不把 callable 写进数据库。
- Agent Loop 恢复未知高风险操作时，若 adapter 返回 `succeeded`、不可重试 `failed` 或明确 `not_found`，会把结果写回 operation ledger 和 RunState；`unknown`、没有 adapter 或 adapter 异常继续要求用户确认。
- `revoke()` 只作为显式 connector 能力提供，超时后不会自动撤销或自动重做；具体 provider adapter 仍需按真实 API 的幂等键、查询语义和撤销语义实现。
- 验证：新增 `test_effect_recovery_adapter.py` 3 passed；`test_effect_recovery.py` 1 passed；`test_tool_runtime.py` 16 passed；`test_loop_stability_behavior.py` 8 passed；`test_run_events.py` 15 passed；AST 通过。

### HTTP connector adapter 收口

- 复用已有 `http_effect_adapter.py`，确认它通过 `EffectAdapter` 契约接入，不自动改变默认 Agent Loop。
- `HttpEffectAdapter` 使用稳定 `operation_id` 调用查询/撤销端点；404 映射为明确 `not_found`，处理中、冲突、网络错误、5xx 和异常响应保持 `unknown`。
- `UrllibHttpTransport` 支持显式 headers、超时和响应大小上限；认证信息只由调用方注入，不写入 operation ledger 或用户可见错误。
- 验证：`test_http_effect_adapter.py` 15 passed；`test_effect_recovery_adapter.py` 3 passed；AST 通过。
- 当前边界：这已经是可接入的通用 HTTP 协议，不是某个支付/消息 provider 的生产适配器；具体 provider 仍需确认端点、鉴权、状态字段和撤销语义。

## 2026-09-29 Phase 80 HTTP 回归收口

- 修正 `test_agent_jobs_http.py` 的依赖覆盖：durable job 路由使用 `require_memory_user`，owner 切换也必须覆盖同一个依赖。
- 修正 fake persistent supervisor：生产 `submit()` 会在未传 `job_id` 时生成任务身份，测试桩改为生成并返回自己的 `job_id`，`payload_version` 使用默认值 `1`。
- 验证：`test_agent_jobs_http.py` 1 passed；`test_worker_job_http.py` 1 passed；`test_persistent_worker_supervisor.py` 11 passed；`test_recovery_http_e2e.py` 1 passed；编译检查和 `git diff --check` 通过。
- Phase 80 durable Agent job HTTP 边界完成。下一模块是 worker 生命周期事件到标准 `RunEvent/SSE` 的统一投影，同时补公平长时压力和 connector cooperative cancellation 验收。

## 2026-09-29 Phase 82：Durable job RunEvent/SSE 投影

- 新增 `project_worker_job_event(s)`：将 queued、租约接管、取消、完成、失败和重试事件投影为标准 `RunEvent`；具体 durable 类型保留在 payload 的 `job_event_type` 中。
- `/jobs/{job_id}/events` 保留原始事件兼容格式，并新增 `run_events`；不复制 payload 正文。
- 新增 `GET /jobs/{job_id}/stream`：SSE `id` 和 `RunEvent.sequence` 都使用稳定的 worker `event_id`，支持 `after_event_id` 重连，终态后自动结束，owner 仍统一返回 404 隔离。
- 验证：`test_run_events.py` 15 passed；durable HTTP、持久化 supervisor、恢复 HTTP 回归均通过；SSE 重连不重复断言通过；编译检查和 `git diff --check` 通过。
- 当前边界：SSE 空闲 60 秒后关闭连接，客户端需要携 cursor 重连；尚未实现 broker 级实时广播、用户配额/权重公平和 connector cooperative cancellation。

## 2026-09-29 Phase 83：公平压力证据与 connector 协作取消

- 新增长时公平压力回归：模拟等待 180 秒的低优先级任务面对 40 个持续高优先级任务，SQLite claim 按 aging 先领取老任务；持久化 supervisor 回归 `12 passed`。
- `ToolRuntime` 新增 `CancellationToken` 和 `cancel_check`；支持 `cancel_token` 的 connector 能主动停止，旧二参数 executor 继续兼容。
- 取消结果按副作用分类：只读协作取消为 `cancelled/failed`，不可协作停止的写操作为 `cancelled/unknown`；不会把未知结果伪装成成功或 retryable。
- Agent Loop 串行和并行只读工具都传递 `run_guard`，在工具返回后重新检查控制面，最终收口为 `stopped_by=cancelled` 或 `lease_lost`。
- 验证：`test_tool_runtime.py` 16 passed；`test_cancel_run_http.py` 3 passed；`test_effect_recovery.py` 1 passed；`test_loop_stability_behavior.py` 8 passed；`test_run_events.py` 15 passed；持久化/HTTP 回归通过；编译检查和 `git diff --check` 通过。
- Phase 83 完成当前单机范围。下一阶段是用户配额/权重公平和具体 connector 的可查询/可撤销协议；没有 connector 协议时继续遵守 unknown-effect 边界。
- 复查时发现 `cancel_check` 若捕获任意异常会掩盖存储故障；已收紧为只接受明确 `ToolCancelled`，Agent Loop 负责转换取消/租约异常，相关回归仍全部通过。

## 2026-09-29 Phase 85：运行中 connector 状态确认与取消协议

- [complete] 为 ToolRuntime 增加可选 `ConnectorOperationController`，取消或超时后按 `operation_id` 调用 cancel/query。
- [complete] 统一 connector 状态归一化：明确失败/取消归为 failed，成功归为 succeeded，运行中/未知归为 unknown。
- [complete] 写操作没有 controller、controller 异常或状态不确定时保持 `ToolError.outcome=unknown`，禁止伪造取消成功和自动重试。
- [complete] 明确已完成副作用的返回文本，避免 succeeded 仍显示“工具执行失败”。
- [complete] 保留旧二参数 executor 与旧 checkpoint monkeypatch 调用方式；只有存在 lease 时才传 `lease_owner`。
- [complete] 新增 connector controller 与 observation 收口回归，相关回归合计 `95 passed`。
- [complete] 修复 controller 已确认 succeeded 但 Observation/operation ledger 仍写 failed 的链路问题。
- [partial] 当前只有 harness 级 controller/adapter 协议，没有真实 provider 的 query/cancel 实现；生产级 provider 一致性、撤销幂等和网络错误分类仍待具体 connector。

## 2026-09-29 Phase 86：HTTP Operation Adapter 参考实现

- [complete] 新增 `http_effect_adapter.py` 和标准库 `UrllibHttpTransport`，把 provider-neutral HTTP query/revoke 接入现有 `EffectAdapter` 契约。
- [complete] 统一 operation_id URL 编码、撤销请求身份、provider 状态和 HTTP 错误映射。
- [complete] 将 running/pending/冲突安全映射为 unknown；明确 not_found 才允许恢复层安全重试。
- [complete] 通过本地 HTTP server 测试真实请求、认证头、撤销 body、响应大小上限，以及网络异常、畸形响应、认证失败、404/409/5xx、取消和成功状态。
- [complete] HTTP Adapter 15 项测试通过；与 effect recovery、ToolRuntime 联合回归保持通过。
- [partial] 仍未绑定真实厂商 API；认证、连接池、provider 具体路径、最终一致性和撤销语义需要下一步按目标 connector 实现。

## 2026-09-29 Phase 87：动态配额审计与持续流量公平证据

- [complete] 新增 `worker_job_policy_events`，在同一 SQLite 事务记录策略创建、更新、删除、actor、前后值和时间。
- [complete] 验证 `max_active` 动态调大/收紧只影响后续 claim，不终止已运行任务。
- [complete] 新增 20 个低优先级任务面对 40 个高优先级服务窗口的持续流量实验；最大等待窗口 25，作为 n=20 的 P99 proxy。
- [complete] 持久化 worker 回归扩展为 `23 passed`，手工入口同步通过。
- [partial] P99 proxy 仍是确定性单机模型，不等于生产 SLA；真实多实例、执行时长、动态 burst 和跨租户预算需线上压测。

## 2026-09-29 Phase 88：标准库 HTTP transport 与撤销语义

- [complete] 新增 `UrllibHttpTransport`，支持 http(s) base URL、认证 headers、JSON body、HTTPError 保留和响应大小上限。
- [complete] 用本地 `ThreadingHTTPServer` 验证真实 query/revoke 请求，不依赖第三方 HTTP 客户端。
- [complete] 区分 query 的 cancelled 与 revoke 的 cancelled 语义，避免把撤销成功写成失败。
- [complete] HTTP Adapter 手工测试 `15 passed`，联合回归 `112 passed`，compileall 和 `git diff --check` 通过。
- [partial] 真实厂商 API、认证轮换、连接池、重试退避和最终一致性仍待具体 Provider。

## 2026-09-29 Phase 89：稳定摘要质量门与回滚

- **问题：** 有版本和 token 上限还不等于摘要质量可控；一个空、超预算或游标倒退的候选摘要可能覆盖旧摘要，导致跨轮事实丢失。
- **解决：** 新增 `summary_quality.py`，统一检查候选摘要是否非空、未超 token 上限、版本与 `covered_message_id` 单调，并支持评测集声明必保留/禁保留事实。
- **回滚：** 质量门失败时保留上一版摘要；没有旧摘要时不伪造新内容。候选通过后才写入 `AgentState.history_summary`。
- **可观测性：** Agent Loop 返回 `summary_quality`，包括 `decision`、`reason_codes`、token 数、版本和游标，便于 Trace 与面试复盘。
- **验证：** `test_summary_quality.py`、`test_context_summary.py`、`test_m02_context_closure.py`、`test_eval_context_policy_complex.py` 共 `9 passed`；随后联合回归仍为 `112 passed`。
- **边界：** 必保留/禁保留事实目前由评测集或上层业务提供，结构质量门不等于自动语义事实核验；真实模型摘要仍需独立评测集、回滚指标和人工抽样。

## 2026-09-30 Phase 90：摘要质量确定性评测入口

- **新增：** `data/eval_scenarios/summary_quality_v1.json`，包含 6 条结构质量场景。
- **指标：** `gate_accuracy`、`rollback_recall`、`false_accept_rate`、`reason_coverage`、`avg_token_count`。
- **结果：** 6/6 正确，gate accuracy `1.0`，rollback recall `1.0`，false accept rate `0.0`，reason coverage `1.0`。
- **验证：** `test_eval_summary_quality.py` 与 `test_summary_quality.py` 共 `5 passed`；直接运行 `python eval_summary_quality.py` 通过。
- **边界：** 这是确定性结构质量基线，不代表摘要的语义正确性、可读性或模型质量。

## 2026-09-30 Phase 91：摘要生成器适配边界

- **新增：** `summary_generator.py` 提供 `SummaryGenerator`、`DeterministicSummaryGenerator` 和 `CallableSummaryGenerator`。
- **接入：** Agent Loop 通过确定性生成器调用现有摘要逻辑，默认输出不变。
- **故障处理：** 模型 callable 抛异常或返回空值时回退确定性摘要，避免摘要故障阻断上下文构造。
- **验证：** `test_summary_generator.py`、`test_summary_quality.py`、`test_eval_summary_quality.py` 共 `9 passed`。
- **问题修复：** 注入模型生成器返回字典时，Agent Loop 原来只调用 `.to_dict()`；现已兼容摘要对象和字典，并加入回归测试。
- **边界：** 尚未绑定 Spark/真实模型；Prompt、usage、超时和语义质量需要下一阶段单独验证。

## 2026-10-01~10-04 补记 Phase 92-94：扩展层、RAG 接入、Subagent/发布治理（此前未入账，按工作区证据补记）

- **扩展层（Phase 92）：** 技能市场（`skill_store.py` + 安装/卸载 API + `docs/skills-market.md`）、连接器（`connector_manager.py`/`connector_source.py` + 内置 `connectors/shell`，`ENABLED_CONNECTORS` 显式启用、未知工具默认 deny）、专家层 Phase 1/1.5（`expert_store.py`：人设 + 技能/连接器收窄 + 模型档位 + token 预算 + 默认回落），前端双端市场组件与 Wave 5 结构化事件（`skill_invoked`/`rag_retrieved`/引用，兼容 legacy SSE）。移动端补工作根隔离（`workroot_store.py` + `user_work_roots` 表）。
- **RAG 接入（Phase 93）：** `rag/` 独立模块接入 `tools.rag` 与 `agent_loop`（`rag_search` 动作 + `rag_retrieved` 事件 + 按运行重置检索日志）；评测开发集 Recall@5 0.98、holdout 0.611、重排后 MRR 0.872→0.898；9-28 状态审计中"M08/M09 未开始"的结论已被本次修正。
- **编排与治理骨架（Phase 94）：** `subagents/`（M11：线程级隔离、并行调度、evidence 验收、写冲突 needs_review）与 `release/`（M15：候选→评测→安全门→人工审批→发布/回滚，`publish()` 三证缺一即拒）。
- **验证：** RAG/subagents/release 相关 97 项通过；扩展层/流恢复/评测 runner 相关 49 项通过。
- **边界：** 专家/连接器存储层无独立单测（依据 2026-10-02 API 烟测）；RAG holdout 泛化差距待真实使用反馈；subagents 非进程沙箱、release 治理不含自动改写器。

## 2026-10-04 Phase 95：延迟 benchmark 失败 Trace 审计与 answer_quality 标注

- **问题：** 9-29 实机对比中 candidate 未过质量/成本护栏，且 90 条 `task_success=0` 未归因；`answer_quality` 标注 0/240，质量护栏处于"整体不可判"状态。
- **归因：** 90 条失败 = answer 管道假影 43（budget 兜底前缀/`_summarize` 空步骤结果兜底覆盖了已流出的正确答案，落点 `agent_loop.py:2395`、`:3072-3077`；含 9 条 done 路径）+ 判据字面假阴性 16（中文答案未含英文关键词原文，reflection 12 条全部语义正确）+ 真实内容缺口 31（multi-file 任务工具观察被压缩隐去 13 条"内容被省略"、空答案 16 条）。
- **标注：** 240/240 补齐（1.0×166 / 0.5×13 / 0.0×61），逐条 `review_note` 记录依据；`latency_benchmark.py --annotate-report` 合并出 `latency-*-labelled.json`（complete）与 `latency-comparison-labelled.json`。
- **结果：** answer_quality 均值 0.704→0.733、task_success 0.617→0.633；性能护栏通过、成本护栏不通过（+4.9% token）；质量护栏仅 2/120 对回退且均为测量假影。原质量结论被假象支配，`MAX_REPLANS=1` 去留需修管道+判据后重跑再判。
- **报告：** `docs/reports/2026-10-04-latency-failed-trace-audit.md`（含修复优先级：P0 answer 管道、P0 判据同义词、P1 观察压缩、重跑验收）。
- **边界：** AI 预标注未经人工抽检；queue_wait 样本为 0，并发队列实验仍待设计；`retry_ok` 复算口径与 runner tool_trace 存在近似偏差（未发现矛盾案例）。

## 2026-10-04 Phase 96：answer 管道与判据修复 + v2 复跑终判

- **问题：** 审计给出的 P0 项——budget 停止/`_summarize` 空步骤结果时已流出的正确答案被固定文案覆盖（43 条假影）；判据要求英文字面词造成 16 条假阴性；`_run_task` 在 workroot 重构后根本跑不通（相对路径被判"未知的根"）。
- **修复：** `_summarize` 纳入 blocked 步骤结果，空 info_lines 时回落 fallback_text → `state.last_result`；`_answer_ok` 支持同义词组并更新 fixture 四处关键词；`_run_task` 改用 `tools.access_rel(task_dir)`。新增 `test_summarize_recovery.py`（6 项）与 `_answer_ok` 测试（4 项）。
- **复跑：** 两臂各 120 条（同 fixture、repeats=3）；重采 1 个被 lease_lost 中断污染的样本（3 行，全部通过）；answer_quality 标注 243 条逐条 review_note。
- **结果：** 性能护栏通过（E2E P95 7.72→7.63s）；成本护栏不通过（+1.65%）；质量护栏 7/120 对随机回退；**`MAX_REPLANS=1` 不进默认配置**。baseline 失败 46→11 条，loop_replan 10→0；v1/v2 绝对 token 不可比（修复后汇总调用真实发生）。
- **验证：** `test_latency_benchmark` + `test_summarize_recovery` + `test_eval_latency_trace` + `test_loop_stability_behavior` + `test_agent` 共 34 项；loop/session/tools/runtime/checkpoint/summary 等回归 91 项，均通过。
- **边界：** 标注仍为 AI 预标注待人工抽检；残余项（观察压缩、0.0 KB 显示、判据同义词扩充、并发队列实验）见审计报告 v2 节。

## 2026-10-04 Phase 97：容量显示、store 单测补账、并发排队实验

- **容量显示：** `tools._human_size`（<1KB 用字节），list_files/glob_files 接入；修复 v2 审计遗留的"0.0 KB=空文件"误判根因。3 项测试。
- **store 单测：** 专家（解析/校验/跳过/回落）8 项 + 连接器（启用/登记/元数据/隔离/冲突/免加载）12 项；测试隔离用唯一子目录规避 Windows rmtree 静默失败导致的跨测试污染。Phase 92 的 partial 项关闭。
- **并发排队实验：** 真实 HTTP 栈（FastAPI + llama.cpp）6 路快问 + 8 路重任务；queue_wait 观测链路（HTTP→supervisor→outcome→traces）9/9 落库；429 排队超时文案与模型失败可区分；Phase B 队尾等待 59.77s，30 秒窗口只放行前 3 个重任务（容量事实，非缺陷）。报告与原始数据入库。
- **验证：** test_tools_listing 3 + test_expert_store 8 + test_connector_manager 12，共 23 项通过；实验 verdict PASS。
- **边界：** 单 worker 配置；单次采样非 P99 校准；实验账号/邀请码留存 auth 库。

## 2026-10-04 Phase 98：真实模型摘要器接线与评测

- **问题：** Phase 89-91 建好了摘要质量门/评测集/生成器边界，但从未绑定真实模型；v2 复跑又发现"汇总意译洗掉字面词"，需要量化模型摘要的事实保留能力。
- **实现：** `pending_messages()` 与 `build()` 同口径；`ModelSummaryGenerator` 模型只重写 text、簿记留给确定性路径、失败自动回退；`SUMMARY_MODEL_ON`（默认 false）接线 agent_loop，token 记入预算。
- **评测：** 两臂对照（确定性 vs Spark-X2.5-4B，6 场景两波）：模型摘要 0 噪声、token -57%、字面事实 13/16 vs 15/16；丢的全部是字面形式变体而非信息；质量门对缺事实摘要正确拒绝回退。
- **验证：** `test_summary_generator` 扩展至 12 项通过；summary/context/loop/session 回归 33 项通过。
- **边界：** 小样本单次采样（not_claimed）；不做语义评分；声明 required_facts 应用稳定词元，同义词组语义待加。

## 2026-10-04 Phase 99：工具观察压缩改造

- **问题：** v2 复跑残余失败（"内容被省略了"）的根因不在 token 预算，而是 `prepare_messages` 对最后一条之外的工具结果无条件打裸标记——多文件任务永远只见最后一条，且 fixture 文件仅 24 字节也照压。
- **修复：** 三道闸（预算门控存根 → 输入预算内逐条收紧 → 历史裁剪兜底）+ 结构化存根（首尾片段 + 可重读提示）+ 失败证据永不压；`_trim` 同步；`check()` 在 pytest 下真正断言。
- **验证：** prompt_context 8 项 + 回归 63 项；v3 复跑 multi_tool_plan/parallel_read 30/30（v2 为 22/30），抽查确认真实理解恢复。
- **边界：** 大结果的存根长度与 check() 断言化的推广待后续切片。

## 2026-10-06 Phase 100：任务账本前端展示收口

- **盘点：** 桌面端已在扩展层工作中做齐（过期审计误导）；缺口=移动端无账本 + 恢复接口 404。
- **实现：** TaskLedgerPanel 抽为共享组件（面板+标签+mergeTaskLedgerEvent）；移动端接入 SSE 消费/done 兜底/会话恢复/新对话清空；修复 api.ts 恢复路径缺 `/sessions` 前缀导致桌面刷新恢复一直静默失败的真 bug。
- **验证：** tsc + vite build 通过；真机浏览器（390×844）E2E：执行中实时步骤/完成态/刷新还原三项全过。

## 2026-10-06 Phase 101：聊天气泡轻量 markdown 渲染

- **问题：** 气泡按纯文本渲染，`**加粗**` 等符号裸露（用户反馈）。
- **实现：** `web/src/markdown.tsx` 零依赖渲染器（React 节点，无注入面），覆盖粗体/斜体/行内代码/围栏/标题/列表；两端气泡接入并补样式。
- **验证：** 桌面+移动真机检查：裸 `**` 0 处、加粗 4 处、列表 1 处，截图确认。
- **边界：** 表格/图片/嵌套列表有意不做；PWA SW 缓存导致开发时需注销 SW 才能见新构建（部署注意项）。

## 2026-10-06 Phase 102：测试断言化推广与真实库清理

- **断言化：** 15 个自研测试文件的 check() 在 pytest 下真正抛错（三种形态分别处理），暴露并修复三类问题：工具数/说明书成本红线过期（如实上调并注明后果）、test_http_smoke 收集错误（pytest 下跳过）、test_auth 直打真实库（补模块级临时库 fixture）。
- **清理：** 真实 auth.db 删除 152 个测试账号、155 个测试邀请码；归属不明的 9 个账号保留待用户决定。
- **修正：** Phase 101 的"SW 缓存旧 bundle"为误诊，sw.js 行为一直正确；真因是替换未生效。start-all.bat 一键启动入库。

## 2026-10-06 Phase 103：自动化流程与 MCP 连接器

- **调研：** 六家 harness 对照（文档入库），选定两条共同底线能力落地：定时任务与 MCP。
- **自动化：** 调度线程 + 两表 + 6 端点 + 双端页面；执行与手动请求完全同链路；烟测全通（调度自动执行过、手动触发答案正确）。
- **MCP：** stdio JSON-RPC 客户端连接器，零依赖；真子进程假 server 协议测试 6 项（含崩溃重启、manager 登记路径）。
- **顺手修的真 bug：** sw.js 只排除 /api 前缀导致全应用根路径 GET 被缓存冻结——改静态白名单 + 缓存版本 v2。Phase 102 的误诊补注一并修正。
- **验证：** 9 + 6 + 24 项测试通过；页面真机验证创建/调度执行/手动触发/SW 修复后实时渲染。
- **边界：** MCP 无 resources/prompts/HTTP 传输；自动化无 cron 全语法；按需给工具仍是候选。

## 2026-10-06 Phase 104：工具说明书精简模式

- **信号：** Phase 102 发现说明书成本越线（45.3%）。
- **实现：** `get_tool_specs(slim=...)` 描述取首句、参数只留类型；3710 → 2281 字符。
- **A/B：** 工具类目 60 条×2 臂——工具正确率两臂 0 错误、token -24%、预算收口 20→11 → **精简设为默认**。
- **验证：** test_tools_spec 5 项 + 相关回归全过。
- **边界：** run_python 等复杂工具在真实使用中的参数表现待观察；按技能收窄说明书是下一刀。

## 2026-10-07 Phase 105：前端排版整体升级 + 自动化会话复用

- **排版：** 全表 155 处字号系统性放大（≈×1.1+1px），正文行距 1.8、段落间距加倍、会话列表加 padding；双端截图自检通过。
- **修复：** 自动化执行按标题复用会话（原实现用拼 id 查询永远 miss，每次执行新建会话刷屏）；验证前后会话数不变。
- **验证：** 9 项自动化测试 + 前端构建通过；桌面/移动截图。

## 2026-10-12 Phase 106：RAG 检索层 BM25 化 + 索引治理与拒答门

- **信号：** 往 `notes/` 放 22 篇 RAG 面试笔记后，dev Recall@5 从 0.98 掉到 0.82、9 项 RAG 测试变红。查下来是两个长期问题被同时揭穿：索引永不刷新（`ensure_index` 判据是"空库才同步"，生产库停在 10-03）+ 同一组绝对基线被抄在 4 个测试文件里，语料一变就全线误报。
- **实现：** `rag/retriever.py` 换 BM25-lite（真实 TF 落库 + IDF + chunk 长度归一；`RAG_SCORER=legacy` 可整条路径回滚，`test_rag_rerank.py` 显式钉住 legacy 守回滚路）；`ensure_index` 改首检必同步 + TTL 300s；新增 `rag_admin.py`（status/sync/rebuild/probe，路径按项目根解析）；`EXCLUDE_DIR_NAMES` 增 `_latency_benchmark`（193 个跑分 fixture）；索引重建 23→29 篇、残留归 0。
- **收益（同语料 A/B）：** dev Recall@5 0.82→0.92、MRR 0.6877→0.8169、hard MRR 0.5486→0.7843；holdout（只在选型门跑一次）Recall@5 0.3889→0.5556、MRR 0.2278→0.4352、hard Recall 0.1429→0.4286。
- **负例集：** 新增 `rag_eval_negatives.py` 22 条（off_domain 10 / near_miss 12），每条带 `absent_terms`，`validate_negatives()` 会真的 grep 语料判失效——写的时候就抓出 2 条已失效的（语料里其实有"工时""集群"）。
- **踩坑：** 拒答门最初按**绝对分数**标定（11.0）。实测 2 个 chunk 的小库里正确命中 top1 只有 4.08（小库 IDF 塌向 0），等于新建库的用户问什么都是"没找到"。改成尺度无关的 `SearchHit.confidence`（该块覆盖 query 多少 IDF 质量），生效值 0.062。
- **待办：** 词法置信度是弱判据——0.062 只挡掉 32% 负例，抬到 0.155 能挡 77% 但误拒 21% 可答题；剩下的幻觉入口要靠 P0.5 的引用对齐（citation_grounded_rate）和提示层"只依据 external_content 作答"。RRF 在新语料下从"没收益"变成"会丢召回"（0.92→0.84），结论已锁进 `test_rag_hybrid.py`。

## 2026-10-12 Phase 107：RAG 链路零调用的发现与工具说明书路由修复

- **信号：** 做 P0.5（引用对齐指标）前查历史数据，发现 `data/assistant.db` 的 748 条 trace（09-14 ~ 10-08）里 **`rag_search` 被选中 0 次**，同期 read_file 3295 / search_files 77；三条独立旁证一致——`trace_events` 无任何 `rag_retrieved`/`citation_emitted`、1164 条 messages 里含 `[C` 的 0 条、含拒答文案的 0 条。即 Phase 93 上线的检索链路从未进过真实调用循环。
- **根因（一条已修）：** `TOOL_SPEC_SLIM=true`（Phase 104 起的默认）只保留描述**第一句**，而 `rag_search` 把"什么时候用"写在第二句，切掉后与 `search_files` 的"在所有笔记里搜内容，返回文件和行号"几乎同义；`read_file` 的时机恰好在首句被完整保留 → 端侧小模型稳定选了另两个。
- **修复：** 使用时机提到首句（"要翻笔记找答案时先用它：…"），并把过度声称的"语义检索"改回如实的"BM25 词面检索"。精简后说明书总长 2280 字符（Phase 104 记录 2281，未变大）。
- **守卫：** 新增 `test_tools_spec.py::test_slim_keeps_routing_cue_for_overlapping_tools`——锁"精简版必须留有使用时机"且"全量描述首句必须就带它"。同类工具的可区分性第一次有了结构断言。
- **排期影响：** Phase 106 的 P0/P1/P0b 优化的是一条零流量链路，指标提升真实但用户可观察变化为 0。顺序改为：先验工具选中率是否脱离 0（需真实模型跑，可计费，待批准）→ 有流量再做 P0.5 引用对齐 → 才谈 P2/P3/P4。
- **教训：** 功能上线 ≠ 功能被用。该项目有 70 项 RAG 测试、50 题评测集、留出集与回归门，却没有一项覆盖"模型会不会选这个工具"。

## 2026-10-12 Phase 108：P0.5 引用对齐审计 + 考卷加路由题（模型离线，先做不需要 GPU 的半件）

- **信号：** 本地模型服务（127.0.0.1:8081）未监听，真跑要用户启动。于是先做 P0.5 里不依赖模型的那半，并把"模型上线后怎么验"的口子先开好。
- **实现：** 新增 `citation_grounding.py`（纯标准库）——解析回答里的显式 `[C#]` 标记、取所在句、与被引块算 term 覆盖率，分 `grounded / unsupported / ambiguous / mentioned_only` 四态。`agent_loop._emit_citations` 弃用"来源被提及即算引用"的旧判据（那个 `citation_count` 没法用），改发带 `grounded` 标志的 `citation_emitted` + 一条 `citation_audit` 汇总；`rag/service.py` 的 `retrieval_log` 扩成 `(query, hits, citations)`，否则编号反查不到素材、审计无从对齐。
- **考卷：** `eval_tasks.py` 加 **T10「翻资料问答（该选中 rag_search·路由题）」**——题面用与笔记标题不共享原词的口语问法（正是 `search_files` 字面匹配抓不到的形态），判卷看有没有真调 `rag_search`，并把失败区分成"改用字面搜索也答上了（路由缺口）"和"什么都没查就答（幻觉）"。考卷从 9 题变 10 题，`python eval_tasks.py` 自检通过。
- **验证：** `test_citation_grounding.py` 12 项（含"举真出处说库里没有的数字"必须判 unsupported、"只提文件名"不得计入引用）；RAG 与工具相关套件合计 68 项通过。
- **两处既有失败（已归因，非本次改动）：** ① `test_stream.py::test_emit_react_mode` 挂在 agent_loop.py:2456"最后一次工具调用返回失败，未能确认任务已完成"——该逻辑在 `git diff HEAD` 的未提交改动里（`test_agent_memory_e2e.py:130` 已断言它），而 test_stream 的假模型还返回早已不存在的 `read_note`；② `test_loop.py::test_state_machine_with_fake_model` 单独跑通过，跟在 test_stream 之后才失败——后者 `model_client.chat = fake_chat` 未 restore，属测试间全局污染。两个文件都不引用 rag。
- **待办：** `GROUNDED_OVERLAP=0.25` 需真实流量复核；`top_k × max_chars` 的 Context Precision 网格可离线跑；`compute_metrics` 里"Recall@k"实为 Hit@K 的改名跨文件影响大（docs/obsidian 与多处测试用此名），留给用户决定。模型一起来就跑 T10 验选中率。

## 2026-10-12 Phase 109：Context Precision 网格（P0.5 收尾的离线半件）

- **新增 `eval_context_grid.py`**：`top_k ∈ {4,6,8,12} × max_chars ∈ {1500,3000,4500}` 十二格，dev 集 50 条纯 CPU 扫描；检索一次取最大 top_k 后各格复用前缀，明细落 `data/eval_reports/context_grid_*.json`。**口径修正**：Hit@5/MRR 算在**实际装进上下文的块**上——被预算裁掉的块模型看不见，等于不存在。
- **四个结论**：① top_k 8→6 严格改进（Hit@5/MRR 分毫不丢，平均上下文少 427 字符，~33 条查询精度上升）；② top_k=4 有暗礁——两道题的 gold 被整个挤出上下文（MRR 0.167→0）；③ max_chars 1500 掉 hard 题、4500 纯稀释，3000 就对；④ top_k=12 与 8 重合，检索排名 6 名之后已饱和。
- **留出集选型确认（一次性）**：(6,3000) vs (8,3000) 在 18 条 holdout 上 Hit@5/MRR 完全相同，字符更省精度更高。没用 holdout 选参数，dev 已无歧义。
- **已应用（同日）**：`rag/service.py` 两处默认 `top_k` 8→6；`tool_rag_search` 的 `max_results` 默认/回退/spec 文案同步 6；`max_chars=3000` 不动；检索层默认 8 保持（那是评测口径）。设计文档新增 §9.7 记录全程；`rag_eval_negatives.py` 复跑通过。

## 2026-10-12 Phase 110：T10 真模型验证通过（路由缺口已闭合）+ 两处观测缺陷

- **主结论：rag_search 选中率脱离 0。** 历史轨迹 0/748；本次 T10（口语化改写问法、与笔记标题不共享原词）累计 9/9 选中并答上原文（裸调 + eval_runner 各跑多遍）。首句路由文案（Phase 107）生效。
- **事故复盘（服务静默退出）：** 首轮考试 3 遍中第 2/3 遍报"没查资料就作答（幻觉风险）"，查证是 llama-server 无日志静默退出（exit 127，日志无报错），agent_loop 返回"[模型调用失败]"文案，**判卷器把基建失败误判成模型幻觉**。已修 `_check_t10`：`stopped_by=error` 一律判"模型调用失败（基建问题），不计入路由表现"。后用 bat 脱管方式重启服务（harness 托管的后台进程疑似会被回收），连续多轮考试服务稳定。
- **未解之谜（记为待查，不阻塞）：** 三轮考试 `rag_retrieved` 事件 0 发射（rag_query_count=0/3、0/2、0/2）但 T10 全过（tool_trace 里有 rag_search）；同条件下裸调 agent_loop 与 spy 复测均正常发射（9/9）。`"action":"tool"` 追加点共 4 处，唯 `approved_resume`（agent_loop.py:1737）无发射钩子，但失败轮 approval_count=0 对不上。非确定性、当前不可复现，下次真实流量出现再抓。
- **附带确认：** top_k=6 新默认在真实链路生效（探针 last_retrieval 返回 6 命中 6 引用）；带引用的回答 0/9——回答均无 [C#] 标记，P0.5 生成层（提示模型引用出处）是下一步。

## 2026-10-12 Phase 111：P0.5 生成层端到端打通 + "plan 模式事件丢失"破案 + GROUNDED_OVERLAP 校准 0.20

- **破案（Phase 110 的"观测缺失"疑点）：不是线路 bug。** `_execute`(3035)→`_drive`(2182/2237)→串行(1997)与并行(1558)两条发射点全部传了 `event_sink`，线路完好。真相是**拒答门拦下长句 query 时不写检索日志**：plan 模式把步骤目标整句当 query（实测 45 字对话腔 conf=0.041 < 门 0.062；同一主题短关键词 conf=0.225 稳过），`build_context` 返回 None、`_retrieval_log` 不落条目，`_emit_rag_retrieved` 拿空日志静默 return → 评测端"0 检索"与"没调工具"无法区分；模型拿"库里没有"就换措辞重试，token 全烧在被拒的检索上（plan 模式 budget_guard 15218 爆表现象同时得到解释）。
- **修复三件（均未提交，等用户口令）：** ① `rag/service.py` 新增 `last_gated()`：被拒的 build_context 留痕 (query, top1置信度, 命中数)，通过门时清空、`reset_retrieval_log` 一并清；② `agent_loop._emit_rag_retrieved`（我的 Wave 5 函数，+13 行）先查 gated 留痕，被拒也发 `rag_retrieved` 事件带 `gated=True`；③ `tools.py` rag_search 的 query 参数说明改为"2~6 个关键词，不要整句"并附实测理由。另 `schemas/event.py` 补 `citation_audit` 进 RunEventType Literal（模型第一次真输出 [C#] 时整条 run 曾 ValidationError 崩掉——此前 0 引用所以缺陷一直潜伏）。
- **服务静默死亡破案：** 日志末尾是字面 `^C`——bat+`start`、`schtasks` 起的实例都会在数秒内收到 console Ctrl 事件被杀（`wmic` 本机已不存在）。**PowerShell `Start-Process -WindowStyle Hidden` 是唯一跨命令存活的起法**（已记入用户环境记忆）。Phase 110 的 exit 127 悬案同源。
- **新发现——语料自污染：** 设计文档 00 号自身在 `notes/` 里被索引，§9.5 大段讨论"工具说明/挑错工具"，BM25 排名压过 T10 真答案（读书笔记.md:4）。门控这次是对的（拒掉了被污染的 top1）。评测集 37 条 gold 均不含设计文档，排除它不动评测口径。**待用户决策是否把元文档排除出索引。**
- **生成层验证（真模型，题面加"笔记里"锚点）：** `tool_rag_search` 把引用指令放素材**开头**（放尾部 4B 不跟随）。8 题端到端：rag_search 过门 4 次，凡素材送到回答带 [C#] 2/4；`citation_audit` 首次产出真实数据（cited=3, grounded=2, unsupported=1, rate=0.667 一例）。隔离测试（直接喂素材）3/3 带引用。
- **阈值校准 0.25→0.20（用户拍板）：** 正确引用 overlap 样本 0.243/0.318/0.318/0.594；0.243 是对 读书笔记.md:3 的忠实转述，被旧阈值差 0.007 误判 unsupported。改 0.20 后 `test_citation_grounding.py` 11 项全过、负例守卫复跑通过、唯一样本改判 grounded。样本仅 4 条，负例边界未被真实流量压过，攒够后须复核。
- **遗留（不阻塞）：** ①一半锚点题路由仍跳过 rag_search 用字面工具答（P3 前持续观测）；②一次工具调用文本泄漏（最终回答是裸 `<tool>rag_search</tool>{json}`）；③react 模式 budget_guard 也出现过 12083 爆表；④`_probe_p05.py`/`_collect_overlap.py`/`_start_model_tmp.bat`/`_run_model_server.bat`/`llama_server*.log` 为临时件，收尾时清理。设计文档 §9.6/§9.6.1 已同步。
- **补录（Phase 111 之后，同日）：** 第二批 6 题采集（累计 14 题）：素材真正送到 7 次、3 次带 [C#]，正确引用 overlap 样本 5 条（0.243~0.594）；新失败模式**编造引用**——第 13 题模型零检索也在回答里凭空标 `[C#]`（内容来自历史轮混入的设计文档段落），`citation_emitted` 正确不发事件但会把该模式藏成"没引用"。`eval_runner` 增加成对指标 `带[C#]标记的回答` vs `带引用的回答`（差值=编造/碰撞），判卷自检通过；设计文档 §9.6.1 同步，负例守卫复跑通过。PowerShell 实例存活约 1.5 h 后同样死亡，起法不变重启。

## 2026-10-13 Phase 112：设计文档排除出 RAG 索引——检索变好，但两块 Wave 6 守卫变红（待决策）

- **改动：** `rag/ingest.py` `EXCLUDE_NAME_PREFIXES` 追加 `"00_RAG设计文档"`（元文档劫持 T10 主题，见 Phase 111；撤回=从元组删项再 sync）。生产库重同步：28 篇、deleted 1、excluded 240。
- **正面效果（dev 集，排除前基线取当日 21:50 报告）：Recall@5 0.90→0.94，MRR 0.813→0.8362。** T10 主题复位：`工具描述 选错 概率` top1=读书笔记.md:3 conf=0.428 过门。负例守卫 ✅。
- **归因实验：** 两块守卫变红确系本次排除引起——临时还原前缀后 `test_rag_holdout::test_reranker_gain_is_smaller_on_holdout`（hold_delta=-0.0028）与 `test_rag_rerank::test_factor_is_stable_across_weight_range`（spread 0.0208>0.01）双双转绿，恢复排除后复红。其余 71 项 RAG 套件全过。
- **含义：** Wave 6 调的 `ABS_HIT_WEIGHT=0.25`（在生产打分路径 `rag/retriever.py:39`）的收益有一部分原来是在**被污染语料**上拟合出来的，清洗后在留出集上增益≈0。这是留出守卫兑现了职责，不是它坏了。
- **一处推断过头，已纠正：** 曾猜"写清楚"系 query 卡门（conf=0.0504）由 abs_hit_weight 压低排名导致——对照 w∈{0.25,0} top1/conf/读书笔记排名完全相同：confidence 只看 IDF 覆盖、不看分数大小。那是正常的 IDF 覆盖缺口（语料里是"写得越具体/选错的概率"），换措辞即过门，不是权重问题。
- **待用户决策：** A) 保持排除，在干净语料上重跑 Wave 6 式 abs_hit_weight 扫描（只用 dev，留出集一次性确认），按结果重定或退役该权重，并同步两块守卫的期望值；B) 撤销排除回到绿色但污染的旧状态。默认推进 A 的准备，不动手改守卫断言。

## 2026-10-13 Phase 113：abs_hit_weight 重扫+一次性留出确认→冻结 0.25；守卫按实测重定义；RAG_GATE 复核不动

- **纠错（上一条 Phase 说过头的话）**：曾写"ABS_HIT_WEIGHT=0.25 在生产打分路径"——不对。生产默认 `RAG_SCORER=bm25`，该因子只活在 **legacy 回滚路径**（`rag/retriever.py` 模块 docstring 与 config.py:71 可证），影响面限于回滚。
- **干净语料 dev 扫描（钉 scorer=legacy）**：MRR 0.6890(w=0)/0.7039(0.15)/0.7175(0.25)/0.7247(0.4)/**0.7280(0.5,0.6 平台)**/0.7135(0.8)/0.7145(1.0)/0.7170(1.5)；Recall@5 峰在 0.4（0.88）。dev 候选定 0.5。
- **一次性留出确认（18 条，只跑一次）否决候选**：hold MRR w=0/0.25/0.5 → 0.2380/0.2352/0.2292，dev 增益不迁移。**处置：ABS_HIT_WEIGHT 维持 0.25 冻结**（常量注释写明证据链），因子退役调参价值。
- **守卫重定义（有据，非挪口径）**：`test_rag_rerank::test_factor_is_stable_across_weight_range` → `test_factor_gains_positive_across_valid_range`（锁定实测曲线带 MRR∈[0.70,0.73] 且区间每点优于 w=0；docstring 记录"稳定性是污染语料上的假象"的更名依据）；`test_rag_holdout::test_reranker_gain_is_smaller_on_holdout` 断言 `hold_delta>=0` → `|hold_delta|<=0.01`（18 条约 1 名的噪声带），并留 2026-10-13 一次性确认数字。重定义后两文件 15 项全绿。
- **RAG_GATE 复核**：干净语料重标定建议 0.0632（误拒预算≤5%）≈ 现行 0.062，**门不动**；该常量第二次经受住语料构成变化。负例守卫 ✅；dev 检索回归 Recall@5=0.94/MRR=0.8362 复确认。
- 设计文档新增 §9.8（含流程教训：元文档进 notes/ 前就该考虑收录取舍）。

## 2026-10-13 Phase 114：P2 句子主切+overlap15% 落地；chunker 版本入哈希修静默缺陷

- 三步走各自过门：去重键 (doc,end_line)（指标一字不差）→ 句子主切（MRR 0.8362→0.8379）→ overlap15%（文档级 -0.004 但语境级 grid 精度升/字符降，按 §9.7 口径保留；20% 档掉 Recall 所以取 15%）。
- **一次性留出确认**：holdout 0.5556→0.6111、MRR 0.4352→0.4370。
- **真缺陷修复**：sync 按文件哈希跳过 → chunker 改了生产库不重建（updated=0 当场暴露）。`INDEX_BUILD_VERSION="p2"` 揉进 content_hash；全量重收 28 篇 330 块，行号可达性 0 不可达。
- rerank 守卫实测带随切片重录 [0.69,0.73]（曲线下移 ~0.004，冻结决定不变）；RAG_GATE 建议 0.0605≈0.062 不动；73 项全绿 + 负例/判卷自检 ✅。
- 真模型端到端：短词 query 过门、[C1]×3、grounded_rate=1.0；样本 overlap=0.243 二次背书 0.20 阈值。
- ast/CSV 分派维持不做（28 篇全 .md，零流量）。设计文档 §9.9。

## 2026-10-13 Phase 115：P3 接线——长句双路检索+RRF 并集，门语义坑当场修正

- 离线 A/B（6 条对话腔，本地模型改写）：Recall@5 0.5→0.667、MRR 0.389→0.471，先坐实收益再接线（§9.5 规矩）。
- 实现：`build_context(..., rewrite, rewrite_min_chars=18)` 双路 `_rrf_merge`；改写器在 tools 层注入，rag 引擎零模型依赖不破；`config.RAG_QUERY_REWRITE` 默认开，异常退回单路。
- **坑**：首版门看"融合列表 top1 置信度"→RRF 第一名来自低覆盖原句路，可信改写路被挤后反被拒（接线测试当场抓住）。改为每路各自 top1 取较大值入闸（与标定口径一致），排序不变。
- 验收：短 query 零额外调用（T10 实测模型给 9 字 query，改写器静默）；长句 tool 级 1.4s 过门；79 项回归全绿、判卷/负例自检 ✅。设计文档 §9.10。
- 观察（不新增待办）：素材送达时的引用服从率仍 ~3/8——4B 指令跟随上限，P0.5 指标已能量化它。

## 2026-10-13 Phase 116：P5 内容折叠落地，效力 schema 挂零流量触发条件

- 测量：计划↔备份整篇复制（4/4 块 containment≈1.0），18/50 dev 题双份进上下文；系列间最高 ~0.5x → 阈值定 0.8 有实测依据。
- 实现：context.py 组装时跨文档 containment≥0.8 跳低分份；query 点名文件名词面豁免（文档定位意图）；同文档 P2 overlap 相邻块够不到阈值不受影响。不动 status/schema。
- 收益：同进对 18→9（余为真实差异段）、平均上下文 2098→1684 字符、入选文件均值 4.26；dev Recall@5 0.94 不动。风险面：dev 唯一备份-only 题已点名豁免，holdout 结构检查无备份-only 题。
- 效力四列（source_kind/authority/effective_until/superseded_by）按 §9.5 教训挂触发条件：冲突判定零流量，备份对已由折叠解决。
- 验收：test_near_dup_fold 新增；全套 80 绿；负例守卫 ✅。设计文档 §9.11。

## 2026-10-13 Phase 117：全卷实跑综合验收（6/10）+ 考卷基建两修 + 残留隔离

- **全卷 10 题真模型跑通**：T10 史首带 [C#] 通过（生成层链路全通的最直接证据）。成绩单其余：RAG Recall@5 0.94/MRR 0.834 与离线一致。
- **失败归因**：T2/T5 同源——notes/ 里 54 个 `_自测扫描/编辑_*` 测试残留污染考卷（T5 答案列了 63 项"笔记"大半是残留；T2 读了残留答"A123 已完成"）。**隔离**到 `data/quarantine-selftest-20261013/`（可回移，未删除），重跑 T2/T5 双双 ✓。T8 是 `_needs_clarification` 过度谨慎（题面明确仍反问，0 调用）——行为问题，涉 agent WIP，挂观察。T9 模型角色扮演"调用了脚本"实际 0 工具——真幻觉，判卷抓对了。
- **考卷基建两修（eval_runner.py）**：①分档准确率分子分母口径不一致（出现过 10/6）→ 分子改只统计有期望档位的 run；②`--only T4 T7` 多题用法文档写了但解析只认第一个 id → 修为收集至下一个 flag 为止。判卷自检 ✅。
- **防复发（test_editing.py）**：残留的根源是收尾只挂在 run_all 末尾、而 check() 在 pytest 下首个失败即 raise 跳过它。清理抽成 `_cleanup_residue()` 并注册 atexit 兜底；实测正常跑/pytest/中途抛异常三条路径 notes/ 残留均为 0。
- **防复发（test_editing.py）**：残留根源是收尾只挂在 run_all 末尾、pytest 首个失败即 raise 跳过。删文件逻辑收敛成 `_cleanup_residue()` 并注册 atexit 兜底；实测正常跑/pytest/中途抛异常三条路径 notes/ 残留均为 0。

## 2026-10-13 Phase 118：P4 向量路落地（自适应补位融合），留出预算用尽即冻结

- 侦察定立项：留出 7 道 miss 词面重合 ≤0.07，纯语义鸿沟，词法无解——P4 依据成立（用户拍板"可以"）。
- 路线：Xenova ONNX（95MB，hf-mirror）+ onnxruntime（app env 3.13 装 1.31；清华镜像无 wheel，pypi.org 直连可用）。torch ST 预评测 dev：lexical 0.94/0.834、vector 0.92/0.838、全量 RRF 0.96/0.903。
- **坑1**：Xenova tokenizer.json 缺 do_lower_case → 分词与训练不一致，dev 0.920→0.840；`.lower()` 修复复现 0.920。逐条推理改批量16后全库 embed 可接受。
- **坑2（设计级）**：全量融合被留出第一次确认否决（holdout R 0.611→0.556，词法精准题被挤）→ 改**自适应**：lex top1 conf≥0.2 时向量整路退场（门槛 dev 定）。
- **坑3（门口径）**：单 cosine 门放 32% 负例进水（窄域 near_miss cos 到 0.598）→ cos≥0.50 **且** top1-top2 margin≥0.05 双条件（负例漏过 0/22），vectors.strong_hit。
- 定稿（留出第二次=最终选型，预算用完冻结）：holdout 0.6111/MRR 0.437→**0.5667**（+30%）；dev 语境 Hit 0.86→0.88、混合检索列 0.94/0.8917；生产口径负例拒答 11/22 不变。诚实结论：**排名增强达成，召回奇迹没有**——7 道鸿沟题多数仍在前五外，能力边界=bge-small 对激进改写的表征上限。
- 工程：chunks.embedding BLOB（迁移+INDEX_BUILD_VERSION=p4 全库回填 330/330）；三态开关 auto/on/off（env 例外仅 RAG_VECTOR，测试套件 off 提速 21.3min→166s）；缺依赖/模型静默退词法，app env 冒烟通过。
- 回归：81 项全绿；T10 真模型端到端 [C#]×2、grounded_rate=1.0。新增 test_p4_vector_paths（免模型）。遗留假设（下一轮评测周期再验，留出不再动）：margin 触发融合、超长块截断、bge-base 升级。设计文档 §9.12。

## 2026-10-13 Phase 119：T8/T9/路由三观察项修复——全部从"报错不可操作/判据过宽"下手

- **T8（plan 起步反问）**：`VAGUE_MARKERS` 的"它"误伤**句内自带产物定义**的任务（"写一个脚本…运行它"）。修：`_DEFINES_OWN_ARTIFACT` 豁免（写/创建+个/一份+脚本/文件/…）；"改一下那份笔记"仍会问（反例测过）。真模型考 T8：✓ 脚本真的写出来了。
- **T9（direct 角色扮演幻觉）**：TOOL_HINTS 没有"运行/执行/脚本/报错"，也不认 `workspace/x.py` 这种点名。修：补词 + `_FILE_REF_RE` 扩展名判据。更深一层：模型把 workspace/… 写成绝对路径被边界拒，拒绝消息没给出路 → 学会用 subprocess 绕路。修：`_boundary_hint` 在工作区一层内找同名文件，报错里直接给可用相对路径。真模型考 T9：✓ 报错→修复→重跑闭环走通。
- **考卷自己的边界错**：eval 的 WS 定义在 notes 外（`NOTES.parent/workspace`），而所有工具锁在 notes——T8/T9 **结构性不可通过**，模型正确回答"文件不在范围"反被判失败。修：WS 挪进 notes/workspace（工具可达），T8 补 setup/cleanup，ingest 排除 `workspace/` 目录与 `_run_python_` 前缀产物（run_python 落盘是审计设计，保留文件但索引不收；本次曾把 7 个执行产物收进知识库，已重同步 deleted:7）。
- **工具误用堵源头**：模型拿 write_note 存 .py 内容（T8 上一轮产生 4 个 .md 假脚本污染索引，已清）。`_looks_like_python` 拒绝并指路 append_file+run_python。
- **路由（内容题跳过 rag_search）**：SYSTEM_PROMPT 实际取 notes-butler expert 正文（agent_loop 的 `_load_default_system_prompt`），规则 5"内容型检索第一步 rag_search，查不到才换工具"同时写进 expert.md 与回退字面量。实测两道历史跳过题（今日结论/面试验收）**第一步都选中 rag_search**，前者还带 [C#]。
- 回归：54 项（loop/tools/editing/ingest_exclude/agent）绿；判卷/负例自检 ✅；dev Recall@5 0.94 不动。真模型考卷 T8✓ T9✓。
- 备注：expert.md 的改动叠在用户 WIP 的 <rules> 标签上，该文件提交由用户随 WIP 处理；agent_loop.py 我的 hunk 可单独摘。
- **规则 5 上考卷全量回归**：动 SYSTEM_PROMPT 后重跑 10 题——T1 闲聊仍 direct 单调用、T6 仍零调用反问（新增检索优先规则没有把不该查的题带偏），T8✓ T9✓ 首过，T10 带引用过。**T7 一度 ✗ 揪出词表滞后**：expert 语气 WIP 让模型口语化（"我没法读取"），deny_words 只有"无法"漏判——补"没法"后 ✓，判卷词表要跟人设演进。整卷当前 10/10（真模型单遍，行为题有随机性，结论以复跑为准）。
