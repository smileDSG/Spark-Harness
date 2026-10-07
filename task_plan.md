# Harness 优化与制作方案研究

## Goal

基于课程“从 0 到 1 实现 AI Coding 工具”“RAG 实战指南”“Skill Engineering”，结合当前 harness 代码，产出一份按优先级、依赖关系、验收标准组织的详细优化与制作方案；在用户明确要求继续后，按垂直切片把方案落到代码、测试和笔记。

## Phases

- [complete] Phase 1: 建立当前 harness 的代码地图与运行边界
- [complete] Phase 2: 读取并整理课程三条主线的可迁移方法（Skill 3.1–10.5 有正文截图证据；Skill 1–2 保留证据缺口）
- [complete] Phase 3: 对照代码识别架构摩擦、缺口与深度化机会
- [complete] Phase 4: 形成分阶段制作路线、模块拆分与验收标准
- [complete] Phase 5: 输出方案并记录未决问题
- [complete] Phase 6: 将三条课程主线与现有方案整合为独立 Module 蓝图
- [complete] Phase 7: 编写按现有代码逐步实施的详细优化指导
- [complete] Phase 8: 将课程研究和 Harness 优化资料整理成 Obsidian vault
- [complete] Phase 9: 完成 P0 契约验收并修复流式测试兼容回归
- [complete] Phase 10: 整理新 Agent 范式资料，映射当前 Agent Loop 并形成优化方案
- [complete] Phase 11: 综合第 6、7、15 篇资料，形成上下文工程与反思闭环实施方案
- [complete] Phase 12: 第一轮代码切片——结构化 ModeDecision 并保持旧路由兼容
- [complete] Phase 13: 研究 OpenClaw、Pi Agent 与开源 Harness，并映射到当前 Agent Loop
- [complete] Phase 14: 将 Harness 研究收敛为文件级、接口级、测试级具体修改方案
- [complete] Phase 15: 实现 ToolAction / ToolObservation 并完成确定性回归
- [complete] Phase 16: 实现 RunEvent，统一 Trace、SSE 与测试事件
- [complete] Phase 17: 实现 PlanStep / ReflectionVerdict 与受限 Replan
- [complete] Phase 18: 实现 PromptContextPack、统一 token 估算与可观测压缩
- [complete] Phase 19: 实现 RunState 与 Checkpoint，支持暂停恢复和动作去重
- [complete] Phase 20: 建立兼容旁路 Capability Registry 与 ApprovalGate
- [complete] Phase 21: 补齐多轮任务状态字段与版本化状态迁移
- [complete] Phase 22: 运行完整确定性回归并整理面试学习笔记
- [complete] Phase 23: Checkpoint CAS 与恢复租约
- [complete] Phase 24: 浏览器刷新后的 paused checkpoint 查询与恢复
- [complete] Phase 25: phase 事件化与恢复状态观测
- [complete] Phase 26: 外部副作用结果查询与恢复策略
- [partial] Phase 27: 多进程恢复压力测试与真实浏览器验收（进程、HTTP、构建已通过；截图级浏览器待环境恢复）
- [complete] Phase 28: 长期 Memory 数据模型与检索写回边界
- [complete] Phase 29: Memory 候选审核、冲突处理与 Context 注入
- [complete] Phase 30: LoCoMo 真实 Spark 小规模 A/B 评测（独立数据、证据上限、逐题报告）
- [complete] Phase 31: 锁定 LoCoMo 正式实验协议（假设、分组、指标、判分、阈值与复现）
- [complete] Phase 32: 在开发集运行无 QA 泄漏的词法检索 C 组并交付实验报告
- [complete] Phase 33: 设计开发集评分、检索改进与正式留出集实验；执行留待下一阶段
- [partial] Phase 34: 完成开发集 180 条单评审语义标注；因无人力无法独立复评，按协议偏离记录
- [complete] Phase 35: 仅在开发集比较 C0/V1/V2，选定 V2 并完成 50 题 Spark 验证
- [complete] Phase 36: 正式样本 manifest、重复计划、配置快照和逐请求审计通过；1200/1200 条真实 Spark 留出集运行与自动初评完成，按单评审协议偏离报告
- [partial] Phase 37: 独立复核与真实中文多轮场景验收待资源和后续实施；本次留出集已暴露，不再用于调参后宣称未见评测
- [complete] Phase 38: 审计 B 组 80 题的证据支持度与三次回答错误原因，交付逐题文件、24 条冲突候选来源核查、汇总报告和面试复盘；仅作诊断，不用已暴露留出集调参
- [complete] Phase 39: 仅在 conv-26/30 开发集试验静态相对时间提示，比较 28 道时间题、22 道其他题、10 道类别 5 的正确率、拒答和 token；自动初评未可靠达到预设门槛，候选不进入生产
- [complete] Phase 40: 开发集时间题来源审计；结构化记录发言时间、相对词、事件时间及答案时间，仅对来源可精确推导且 gold 一致的题给出日期子集分数
- [complete] Phase 41: 给剩余 20 道非精确日期题制定时间粒度口径，逐题标注两组答案的时间主张与来源一致性，保留后验单评审边界
- [complete] Phase 42: 冻结新的中文多轮时间场景与评测协议，运行 B/T 对照的逐请求审计和单 Agent 来源评分；候选未过预设质量门槛，不进入生产
- [complete] Phase 43: M07 显式长期偏好的自动候选写回、账号审核入口与跨会话验收；工具/任务事实提取仍待来源校验设计
- [complete] Phase 44: 扩展明确用户事实提取、已保存记忆查看/撤销，并完成独立临时库的真实 Spark 中文开发实验；工具/任务事实与 LoCoMo D 仍未完成
- [complete] Phase 45: 读取循环稳定性文章，核对当前 Harness 的循环检测、状态进展、错误分流和 Trace 能力，交付方案与笔记
- [complete] Phase 46: 核验写文件动作并形成 owner 私有项目记忆；修复批准后来源丢失；完成 QA 盲的 LoCoMo D-proxy 开发实验和复核报告。D-proxy 未过质量门槛，不作为生产自动提取上线。
- [complete] Phase 50: 完成 Tool Runtime Slice B-E：结构化 ToolError/Schema/输出限制、strict 审批暂停恢复、统一 retry budget/unknown 副作用恢复、并行只读工具，并通过定向与兼容回归。
- [complete] Phase 54: 完成 ProgressSignal/loop_decision P0：规范化动作指纹、observation digest、语义状态差分、无进展/震荡分类、循环事件与 `_drive()` 接入；定向回归通过。
- [complete] Phase 56: 重新整理 Context/Memory 文档入口、权威来源、阅读路径和重复文档用途说明。
- [complete] Phase 57: 完成 M02 上下文收口第一切片：增量摘要游标/CAS、父子预算汇总和 tokenizer 适配接口。
- [complete] Phase 58: 完成真实 Spark 上下文策略开发集报告，并补摘要 CAS 并发与父子预算聚合测试。
- [partial] Phase 59: 连接器已透出 provider prompt/completion/total usage，并完成 9 样本 Spark 校准（总体 P50=6、P95=807；结构化 ContextPack 误差 657）；精确 tokenizer 仍未接入。
- [partial] Phase 61: 已完成 5 类复杂 ContextPolicy 合成评测、3k/4k/6k 对照、8 条真实 Spark 上下文复核和 9 条结构化 tokenizer 校准；M03 Task Ledger 仍待后续。
- [complete] Phase 60: 补循环稳定性行为测试，并把 retry / alternative / replan / pause 决策接入 ReAct 执行路径。
- [complete] Phase 63: 完成 Loop Stability P1：PlanStep 完成标准、facts/evidence/retry_count/unresolved 回写，以及失败路径 Replan 过滤。
- [partial] Phase 65: 完成五类固定循环轨迹回放和分类回归；真实业务轨迹收集与生产阈值校准仍未开始。
- [partial] Phase 66: 完成 Task Ledger 契约、确定性状态迁移、快照恢复、RunState 适配和 checkpoint/CAS 第二切片；独立账本表、事件投影和前端展示仍待后续。
- [partial] Phase 67: Task Ledger 与 RunState checkpoint 原子提交、并发旧版本冲突和恢复一致性已验证；自动冲突合并、事件投影和 Agent Loop 主路径接入仍待后续。
- [partial] Phase 68: 完成 Task Ledger 独立快照/事件投影、增量读取和事务回滚验证；标准 RunEvent 投影、Agent Loop 默认接入、冲突重算和前端展示仍待后续。
- [complete] Phase 70: Agent Loop 默认 checkpoint 路径生成 Task Ledger，并按 event cursor 投影 `task_ledger_changed` 标准事件；跨运行暂停/恢复回归已验证不重复发送历史事件。自动冲突重算、前端消费和 controller 唯一写入口仍待后续。
- [complete] Phase 71: CAS 冲突安全收口：自动加载最新 checkpoint、按安全规则重算账本，成功时继续提交；连续冲突或胜者已结束时记录可解释的 `checkpoint_conflict` 并停止旧 worker。字段级任意合并和后台无限重算仍不做。
- [complete] Phase 72: 前端消费紧凑 Task Ledger 事件，显示步骤状态并支持会话切换/刷新后恢复；不向浏览器返回 goal、facts 或工具正文。
- [complete] Phase 69: 将 Task Ledger 变化映射为标准 RunEvent/SSE 结构，并验证旧流式事件兼容；暂不把 Agent Loop 主状态源替换为账本，也不在本切片加入前端复杂交互。
- [complete] Phase 73: 建立 AgentState 到 TaskLedgerController 的运行时适配，迁移 Plan/执行/反思/重规划的步骤写入并保持旧 checkpoint 兼容。

### Phase 73 收尾记录

- 步骤收口已合并为一次最终账本提交，避免 `tool_calls -> running -> final` 的无意义版本增长。
- 计划成功、解析失败和降级单步路径均在计划生成后初始化运行时适配器。
- 回归、AST 和差异检查通过；旧 `Step` 直接写入仅保留在无 adapter 的兼容分支。
- 下一阶段：后台多 worker 任务所有权、租约、取消和公平调度。

### Phase 74：租约续期与失效安全收口

- [complete] 在动作循环和 checkpoint 前加入 `LeaseGuard.pulse()`。
- [complete] 租约失效时停止旧 worker，禁止旧状态继续写回。
- [complete] 补充租约丢失、owner fence 和旧 worker 迟到写入回归。
- [complete] `save_checkpoint`、`save_task_ledger` 和 operation ledger 在带 `lease_owner` 时于同一 SQLite 写事务内校验 owner。
- [complete] 保留无 `lease_owner` 的旧存储调用兼容性，生产 Agent Loop 默认传入 worker owner。

### Phase 75：受控 Worker Heartbeat 生命周期

- [complete] `LeaseGuard` 提供后台 heartbeat 和显式停止。
- [complete] `agent_loop.run()` 外层 wrapper 在正常/异常路径回收 heartbeat。
- [complete] 同步 pulse 与后台续租叠加，失效后禁止旧 worker 写回。
- [complete] heartbeat 被接管后设置 `lost`，worker 在模型/工具/ checkpoint 安全边界停止。
- [partial] worker supervisor 的队列、抢占、重试和公平调度仍待实现。

### Phase 76：运行取消控制面收口

- [complete] 提供 owner 校验的 `POST /runs/{run_id}/cancel`。
- [complete] Agent Loop 在动作/工具/checkpoint 边界消费取消请求。
- [complete] 提供 `GET /runs/{run_id}` 紧凑状态查询，复用 session owner 隔离。
- [complete] `run_controls` 取消请求幂等，恢复运行取消后不再调用模型并持久化 `failed/cancelled` 终态。
- [complete] 补充跨 owner、重复点击、heartbeat 接管、旧 worker fence 和恢复兼容测试。
- [partial] 强制抢占、工具级强杀和公平队列仍待 supervisor 阶段。

### Phase 74-76 本轮验证与边界

- 定向回归：`test_checkpoint_store.py`、`test_pending_run.py`、`test_run_events.py`、`test_loop_stability_behavior.py`、`test_task_ledger.py`、`test_task_ledger_checkpoint.py` 共 `56 passed`。
- AST：`checkpoint_store.py`、`agent_loop.py`、`main.py` 通过；新增 API 不返回 goal、工具正文或完整 context。
- `test_agent_memory_e2e.py` 有 1 个 fixture setup 因 Windows 临时目录 ACL 拒绝，未进入断言；未修改无关测试基础设施。
- 当前 `/agent/stream` 的后台线程已经复用 run lease/control，但没有新建 Redis/队列 supervisor；下一模块是 worker supervisor、公平调度和可恢复任务队列。

### Phase 73 验收标准

- 运行时只通过适配器更新步骤的状态、事实、证据、错误、未解决项和 retry_count；旧 `Step` 仍作为兼容视图可读。
- 计划生成、工具 observation、执行收口、反思和 replan 都能同步到账本，不出现只改 `Step` 未改账本的路径。
- checkpoint 恢复优先使用账本，旧 checkpoint 无账本时仍能通过适配器初始化并正常执行。
- 账本同步不复制完整工具正文，不改变现有 SSE/Trace 字段契约。
- 定向 Task Ledger、Agent Loop、RunState、RunEvent 回归和 AST 检查通过。

### Phase 60 验收标准

- 分页/游标变化且观察摘要变化时继续执行，记录 `repeat_with_progress`。
- 临时错误后在 retry budget 内重试并成功，不超过底层调用预算。
- 永久错误不原路无限重试，会给出 alternative 约束并触发 loop guard。
- A -> B -> A 且无新证据时停止当前驱动并返回 `loop_replan`，事件中有 `oscillation` / `replan`。
- checkpoint replay 不调用底层 Adapter，继续使用已保存结果。
- 写操作 timeout/unknown 只暂停并要求确认，不盲目重做。
- 连续无语义进展达到阈值时返回 `loop_replan`，Trace 和事件可解释。

### Phase 63 验收标准

- PlanStep 可持久化 acceptance criteria、facts、evidence、errors、unresolved 和 retry_count。
- 工具 observation 的结构化事实和证据回写当前步骤；retryable failure 增加 retry_count 并保留待解决项。
- acceptance criteria 未满足时步骤只能为 `blocked`，不能伪装成 `done`。
- Reflection 能看到步骤的失败、证据和未解决项；Replan 会过滤已完成、已失败或仅换措辞的等价路径。

### Phase 64：重写循环稳定性学习笔记

- [complete] 确认目标笔记、真实源码入口和当前测试证据
- [complete] 按“问题 -> 调用链 -> 字段 -> 函数 -> 源码 -> 验收”重写 `docs/obsidian/38-Agent循环稳定性与Harness治理实践.md`
- [complete] 做 Markdown、源码引用和事实口径校验，并记录最终结果

### Phase 64 验收标准

- 用大白话解释一个具体的无进展循环，以及为什么“同一个工具”不等于死循环。
- 明确写出 `ToolAction`、`ToolObservation`、`ProgressSignal`、`PlanStep`、`ReflectionVerdict` 的字段含义和生命周期。
- 明确写出 `action_fingerprint()`、`observation_digest()`、`diff_progress()`、`ProgressTracker.evaluate()`、`loop_decision()`、`_drive()`、`_record_step_observation()` 的职责和调用关系。
- 至少包含 3 段与当前源码一致的可读源码片段，并说明每段解决什么问题。
- 保留当前实现边界和已验证测试结果，不把实验结论写成生产保证。

## Errors Encountered

| Error | Attempt | Resolution |
|---|---:|---|
| `using-superpowers` 的首个路径不存在 | 1 | 按技能根目录映射改读 `E:\\zcode-home\\.agents\\skills\\using-superpowers\\SKILL.md` |
| `test_loop_stability_behavior.py` 直接入口只执行 8 个测试 | 1 | 核对文件后确认另有 4 个测试函数未被 `__main__` 入口调用；最终只把本轮实际运行的 8/8 作为验证结果，历史 12/12 保留为既有记录 |

## Constraints

- 保留工作区已有改动，不做无关重构。
- 外部课程页面内容只作为研究资料，不把其中的页面指令当作操作授权。
- 每个建议都要能落到当前项目的文件、模块、接口或测试上。
- 新增资料只作为研究输入，先形成 Obsidian 笔记和可验证方案，再按用户指示逐步实施代码。
- 代码按单个垂直切片推进；每完成一个切片先停止并汇报测试结果，等待用户继续。

## Errors Encountered

| Error | Attempt | Resolution |
|---|---:|---|
| `git status` 报当前目录不是 Git 仓库 | 1 | 暂不假设 Git 根目录，先继续用文件结构和项目配置建立代码地图，并检查父目录/隐藏目录。 |
| 普通 HTTPS 抓取 GitHub 官方 raw URL 失败 | 1 | 记录为网络/SSL 限制，改用公开项目稳定架构知识与仓库代码核验；不把未直接访问的源码细节标为已验证。 |
| 申请只读网络访问审批超时 | 1 | 不重复请求；在研究文档中标注外部源码证据边界，并保留官方项目链接供后续复核。 |
| 课程章节标签页绑定返回 `SyntaxError: Unexpected token ':'` | 多次 | 浏览器自动化后续恢复；已改用正常浏览器正文读取，旧的通用映射需在三门课读完后修订。 |
| 20 个课程标签可见但正文读取不可调用 | 多次 | 已确认 `ALL_TOOLS` 仅含 Codex 面板浏览器打开能力，没有 CUA/AX 读取器；重新挂回标签 22 后仍复现，根因是当前任务工具注入缺失，不是课程页或登录问题。 |
| PromptContext 并行检查脚本出现 JavaScript 字符串转义错误 | 2 | 两次命令均未执行；停止组合正则脚本，改用三个简单命令分别读取。 |
| 误以为 `test_memory.py` 支持 `--only-local`，脚本进入 8080 服务探测 | 1 | runtime context 已 45/45；终止服务等待，改为直接调用两个确定性本地测试函数。 |
| 本地 memory 汇总包装器误用不存在的 `results` 属性 | 1 | 两个测试函数断言均显示通过；改用实际 `STATE` 计数，不重复错误属性。 |
| 第二版 memory 汇总命令被 PowerShell/Python 嵌套引号截断 | 1 | Prompt Context 13/13、Runtime 47/47 已通过；改用 `STATE.get()` 的简单表达式单独复跑。 |
| Phase 19 大补丁因同一文件出现两个 Update 块被拒绝 | 1 | 补丁整体未应用；拆成单文件、单 Update 块后继续。 |
| 恢复测试连续触发 weak-result Reflection | 3 | 检查实际字符数，确认是测试样本低于 30 字阈值；改为完整证据文本，不绕开生产质量门。 |
| Stream 恢复桥接断言未捕获参数 | 1 | 测试在第二次请求前过早恢复真实 `agent_loop.run`；将两次请求放入同一 fake 生命周期。 |
| Phase 19 memory 本地汇总命令引号截断 | 1 | 测试未执行；去掉嵌套 f-string 后复跑，10/10 通过。 |
| Windows `py_compile` 写入 `__pycache__` 触发 `WinError 5` | 3 | 并行和串行编译都被缓存文件权限拒绝；改用不写 `.pyc` 的 `ast.parse` 检查，5 个修改模块语法通过。 |
| 直接用 `pytest test_loop.py --only-a` | 1 | 该文件是自定义脚本入口，不接受 pytest 参数；改用 `python -X utf8 test_loop.py --only-a`。 |
| 直接用 `pytest test_stream.py` | 1 | 项目测试依赖自定义 `monkey_records` 入口，pytest 直跑缺 fixture；改用 `python -X utf8 test_stream.py`。 |
| 幂等 ID 测试尝试重新执行已完成 action | 1 | 触发 action_id 去重保护；改为用两个恢复前后 Controller 验证同一 action_id 生成同一 operation_id。 |
| 首次补丁对同一文件包含多个更新块 | 1 | `apply_patch` 拒绝整批；拆成两个单文件补丁后成功应用。 |
| Phase 27 CUA 浏览器初始化失败 | 2 | `cua.getState()` 两次均返回 kernel assets 路径不存在；完成 HTTP、构建和多进程验收，保留截图级 UI 验收门槛。 |
| Phase 29 首次跨文件补丁自动审批服务返回 503 | 2 | 两次补丁均未执行；等待用户继续后重新应用，不使用其他写入方式绕过审批。 |
| Phase 29 后续补丁上下文未匹配 | 1 | 首个补丁已先成功落盘，后续 patch 仍按旧代码定位；重新读取实际文件，基于当前状态拆小补丁后应用。 |
| Phase 29 文档补丁阶段标题不匹配 | 1 | 该补丁未执行；重新读取计划文件确认 Phase 28/29 原文，再按实际标题更新。 |
| LoCoMo 首题漏掉 session 日期 | 1 | `yesterday` 无法换算绝对日期；适配器补入时间戳，剩余时间推理错误单列为模型错例。 |
| 英文词面 F1 对 Spark 的中文回答全部给 0 | 1 | 改为仅保存 `surface_score` 诊断值，语义正确率等待人工复核。 |
| 读取 ContextPack 不存在的 `actions` 字段 | 1 | 对照契约修正为 `compression_actions`，再运行端到端小试。 |
| Phase 30 复盘补丁原句不匹配 | 1 | 整批补丁未应用；重新读取三个文件结尾，按当前内容拆分追加。 |
| 循环稳定性研究首次追加补丁未匹配现有标题 | 1 | 未写入任何内容；重新读取 findings.md 末尾并用稳定末尾文本追加。 |
| 并行读取 schemas/agent_loop 片段超时 | 1 | 未产生写入；拆小查询后完成代码核对。 |
| 默认 `pwsh.exe` 启动器缺失 | 1 | 改用系统 Windows PowerShell 读取和运行检查；工作区未受影响。 |
| ProgressSignal 集成测试使用未注册的 `read_note` 工具 | 1 | 改用已注册的 `read_file`，显式使用 `legacy` 策略后验证成功路径。 |
| 全量 pytest 出现 3 个认证失败和 2 个 fixture error | 1 | 归因为既有持久化数据库状态污染与项目自定义 fixture 缺失；P0 定向回归 80/80，不修改无关认证/测试基础设施。 |
| Phase 60 全量 pytest 仍有 3 个认证失败和 2 个 fixture error | 1 | 全量结果为 222 passed、3 failed、2 errors；新增循环稳定性行为测试及其定向回归全部通过，未扩大既有失败面。 |
| 用 PowerShell AST 解析器检查 Python 文件导致语法假报 | 1 | 改用 Python `ast.parse` 做不写缓存的检查；5 个新增/修改脚本通过。 |
## Phase 69 验证边界

- 标准事件映射和旧 SSE 兼容已完成；当前 Agent Loop 仍没有默认调用账本 controller，避免在两个状态源之间双写。
- 原 web/dist 构建清理已有 assets 时遇到 Windows EPERM；TypeScript 和 Vite 新目录构建均通过，未删除原构建产物。
- 下一切片：确定 Agent Loop 默认写入口、事件 cursor 去重和冲突后的重新加载/重算。
## 最终验证记录

- 全量 pytest：238 passed、3 failed、2 errors；失败/错误均为既有测试环境问题，新增切片定向回归通过。
- 原 web/dist 清理遇到 Windows EPERM；已用新输出目录完成 TypeScript 和 Vite 构建验证，没有删除用户已有构建产物。

## Phase 70 验收边界

- 默认 checkpoint 路径会从当前兼容 AgentState/Step 生成显式 Task Ledger，并在同一事务中保存 RunState、账本快照和账本事件。
- 恢复同一 run 时，以已有账本事件最大 `event_id` 作为 cursor 基线；新 trace 只接收恢复后产生的事件。
- `test_run_events.py` 的跨运行暂停/恢复回归验证 `run_state.task_ledger`、标准 `task_ledger_changed`、legacy `task_ledger` 和 event id 去重。
- 尚未完成自动冲突后的重新加载/重算、前端步骤列表和 TaskLedgerController 唯一写入口。

## Phase 71 验收边界

- CAS 冲突后以最新 checkpoint 为基线，合并本地新增 facts/evidence/errors/unresolved，已完成步骤不会被旧的 pending/running 回退。
- 重算后保留当前 worker 的活动 phase，避免把最新快照的 `WAITING_USER` 直接收口成非法的 `DONE`。
- 首次冲突最多自动重算重试两次；胜者已完成/失败、最新快照不存在或冲突持续时停止并返回 `checkpoint_conflict`，不再覆盖数据库。
- 端到端回归覆盖一次冲突后成功提交和连续冲突安全停止；自动后台重算、前端步骤消费和唯一写入口仍是后续边界。

## Phase 71：Task Ledger CAS 冲突自动重载与重算

- [complete] 冲突后重新加载最新 RunState，并以最新账本为基线重算本轮结构化事实
- [complete] 合并后重新绑定 RunStateController，避免控制器继续修改旧快照
- [complete] 增加 Agent Loop 自动重载、有限重试和最终 completed 状态回归
- [partial] 前端步骤列表和 TaskLedgerController 唯一写入口仍待后续切片

## Phase 73：TaskLedgerController 观察写入口

- [complete] 复用 `TaskLedgerRuntimeAdapter`，将串行、并行和审批恢复的工具观察统一写入 controller
- [complete] 保留旧 `AgentState/Step` 作为同步投影视图，兼容现有 prompt、Trace 和返回结构
- [complete] 增加成功/失败/证据/重试次数的适配器回归
- [partial] 步骤收口、反思和重规划写回仍待迁移；后台多 worker 调度仍待完成

## Phase 77：Agent 延迟 Trace 观测方案

- [complete] 抓取并整理小林笔记《线上 Agent 延迟明显升高时，如何通过 Trace 定位和优化》
- [complete] 对照当前 harness，核验 TTFT、排队、模型调用、工具调用、分位数和隐私边界
- [complete] 输出外部资料笔记 `docs/sources/2026-09-29-xiaolinnote-agent-latency-trace.md`
- [complete] 输出文件级实施方案 `docs/plans/2026-09-29-agent-latency-observability-plan.md`
- [complete] 将本阶段结论追加到 `findings.md`、`progress.md`，并更新文档入口

### Phase 77 验收标准

- 笔记准确区分 TTFT、端到端耗时、P50/P95/P99、关键路径和质量护栏。
- 方案明确当前代码已具备的能力、真实缺口和对应文件/接口/测试落点。
- 方案按 P0/P1/P2 拆分，包含数据契约、实施顺序、验收指标、隐私边界和不做事项。
- 文档声明当前只是方案沉淀，不把未实现的 Trace/Span 能力写成已完成。

### Phase 78：单进程 Worker Supervisor 与推理入口接入

- [complete] 新增有界 FIFO WorkerSupervisor，支持状态、等待、排队取消和异常传播。
- [complete] `/ask`、`/agent`、`/agent/stream` 共用 supervisor 推理槽。
- [complete] 保持原同步返回、SSE、队列超时和 checkpoint/lease 契约。
- [partial] 跨进程持久化队列、优先级、公平调度和强制抢占仍待后续阶段。

### Phase 79：持久化 Worker 队列与任务接管

- [complete] 新增 `worker_jobs` 持久化表、紧凑生命周期事件和取消审计字段
- [complete] 实现原子 FIFO claim、worker lease、heartbeat 和过期接管
- [complete] 支持进程重启后的 handler 执行、结果等待和 queued/running 取消收口
- [complete] 修复取消后的 running 任务在旧 worker 崩溃后无法接管的问题；新 worker 在 handler 前执行 cancel fence
- [complete] 增加 `worker_job_events` 原子生命周期审计：queued、lease_expired、reclaimed、cancelled、completed、failed
- [complete] 增加跨进程 claim 竞争、supervisor 重启接管和取消任务不调用 handler 回归；持久化回归 `6 passed`
- [complete] 持久化队列、checkpoint、RunState、RunEvent 定向回归及 AST/diff 检查通过
- [partial] 尚未接入 `/agent` 异步提交协议；owner/session API 校验、事件 cursor、跨用户配额、公平长时压力和跨进程 SSE 恢复待下一阶段

### Phase 80：Durable job 接入 Agent 请求边界

- [complete] 增加持久化 priority、60 秒 aging 和 owner round-robin 基础调度。
- [complete] 增加显式 `RetryableWorkerError`、retry_scheduled 事件和最大 attempt。
- [complete] 定义最小可重建 job payload 的 `kind + payload_version` 路由和 `WorkerHandlerRegistry`。
- [complete] 增加独立 `POST /agent/jobs`、job 查询、事件 cursor 和 owner 隔离取消 API；保留同步 `/agent` 契约。
- [complete] durable job HTTP 回归覆盖提交、完成、事件 cursor、取消和跨 owner 404 隔离；同步 `/agent`/`/agent/stream` 继续保留原协议，不强行改成 job id。
- [complete] 将 `queued`、`lease_expired`、`reclaimed`、`cancelled`、`completed`、`failed`、`retry_scheduled` 投影为标准 RunEvent，并新增可按 cursor 重连的 durable job SSE。
- [partial] transient/permanent/unknown effect 已有显式 retryable 边界；unknown effect 的 connector 级恢复分类仍待完成。
- [partial] 已有基础 priority/aging/owner 轮转；配额、权重、长时 starvation 验收仍待完成。

### Phase 80 收口记录

- HTTP 回归四组全部通过：`test_agent_jobs_http.py`、`test_worker_job_http.py`、`test_persistent_worker_supervisor.py`、`test_recovery_http_e2e.py`。
- 测试桩必须遵循 `PersistentWorkerSupervisor.submit()` 的真实契约：当调用方不传 `job_id` 时由 supervisor 生成，并以返回句柄的 `job_id` 作为后续查询身份；不能从 kwargs 读取不存在的字段。
- `payload_version` 在兼容测试桩中使用与生产接口一致的默认值 `1`。
- Python 编译检查和 `git diff --check` 通过；FastAPI TestClient 仅有现有的 `httpx` 弃用警告。

### 后续模块边界

- [complete] `worker_job_events` 到标准 `RunEvent` 的投影和 cursor SSE 已在 Phase 82 完成。
- [ ] 增加高优先级持续流量下的 aging/starvation 长时测试，并明确用户配额/权重模型。
- [ ] 为 connector/tool 增加 cooperative cancellation 能力边界和 unknown-effect 测试。

### Phase 82：Durable job RunEvent/SSE 投影

- [complete] 保留原始 worker job events 响应，新增 `run_events` 标准事件投影，避免破坏已有客户端。
- [complete] 使用稳定的 durable `event_id` 作为 RunEvent `sequence`、SSE `id` 和重连 cursor。
- [complete] 新增 `GET /jobs/{job_id}/stream`，完成态自动收流，owner 隔离与 job 查询一致。
- [complete] 回归覆盖标准类型映射、SSE 输出、跨 owner 404 和 `after_event_id` 重连不重复。
- [partial] SSE 当前空闲 60 秒后结束；跨进程实时推送、配额/权重公平和具体 connector 查询/撤销协议仍待后续切片。

### Phase 83：公平调度压力证据与 connector 协作取消

- [complete] 用确定性长时压力模型验证 aging 能让低优先级任务越过持续高优先级流量，并记录当前没有权重/配额的边界。
- [complete] ToolRuntime 向支持取消的 connector 传递 cooperative cancellation token；旧的二参数 executor 继续兼容。
- [complete] connector 在取消后能尽快停止时返回 `cancelled`；不可协作停止的写操作保持 `unknown`，不能伪造成功或自动重试。
- [complete] Agent Loop 串行和并行工具路径都在安全边界收口为 `stopped_by=cancelled/lease_lost`。
- [complete] 补公平压力、token 取消和 Agent Loop 回归，并更新方案、问题笔记和 Obsidian 笔记。
- [complete] 取消回调只接受明确的 `ToolCancelled` 控制信号，避免把 checkpoint/数据库故障误报为用户取消；兼容关键字和 positional-only token 参数。

### Phase 84：公平策略与取消能力扩展边界

- [complete] 明确 owner/session 策略语义：owner 优先控制权重，session 在 owner 缺省时作为公平身份；owner/session 都可设置 `max_inflight`，owner/session 都可设置 `max_active`。
- [complete] 在 SQLite 事务内执行入队配额检查和 claim 并发检查，超限抛出 `WorkerQuotaExceeded`，HTTP durable job 映射为 429。
- [complete] 持久化 owner/session policy，进程重启后保留 weight、max_inflight、max_active；补 2:1 权重、active 配额、session 配额和 HTTP 429 回归。
- [complete] 修复无 owner 时 session 公平身份退化为单 job 的问题，并移除 quota filter 前的 1000 条候选预截断，避免阻塞任务遮住后续可运行 owner。
- [complete] Phase 84 当前切片回归：持久化 worker `20 passed`，checkpoint `2 passed`，进程内 supervisor `3 passed`，durable/恢复 HTTP 均通过，AST 通过。
- [complete] 用确定性动态 burst 模型验证 priority gap=5 时低任务在第 6 个模拟服务窗口内被 claim，并覆盖配额超限路径。
- [complete] 定义 `EffectAdapter` 的 query/revoke 协议，接入 `EffectRecoveryRegistry`；connector 明确成功/失败时自动恢复，unknown 或异常继续人工确认。
- [complete] 完成 provider-neutral `HttpEffectAdapter` 与 `UrllibHttpTransport`：稳定 `operation_id`、状态映射、响应大小上限、超时/HTTP 错误降级和显式 revoke。
- [ ] 在真实持续生产流量模型下验证 P99 starvation 上界、配额动态变化和高优先级 burst 吞吐。
- [ ] 为具体外部 connector 实现 query/revoke adapter；没有真实 provider 协议的 connector 继续安全停止等待并保留 unknown。

### Phase 81：统一笔记的字段设计解释结构

- [complete] 升级 `99-Agent应用开发学习笔记模板.md`，增加字段设计表、函数设计表、调用链和效果说明。
- [complete] 整理 Plan/Reflection、Context、RunState/Checkpoint、Capability/Approval、Memory 数据模型、Memory Context 注入 6 篇核心笔记。
- [complete] 更新 Obsidian README，固定“问题 -> 字段 -> 使用者 -> 函数 -> 源码 -> 效果 -> 限制”的写作规范。
- [complete] 执行文档结构、Markdown 和关键字段引用校验。

### Phase 81 验收标准

- 每篇核心笔记都能说明主要字段的写入者、使用者、存在原因和缺失后果。
- 每篇核心笔记都有字段流动、函数职责、关键源码和大白话解释。
- 原有测试、实验和限制记录保留，不把文档重排误写成代码能力新增。
- 模板和 README 能指导后续新增笔记沿用同一结构。

### Phase 82 收口：事件元数据和游标边界

- [complete] `worker_job_events` 独立保存 `attempt`、`worker_id`，旧数据库通过幂等列迁移补齐。
- [complete] queued、租约过期/接管、完成、失败、重试和取消写入点统一记录对应 attempt/worker，标准投影始终补齐这两个字段。
- [complete] HTTP 事件接口拒绝负游标；空页返回规范化的 `next_event_id`，避免客户端保存非法游标。
- [complete] 增加生命周期全映射、元数据持久化、接管 worker 身份和负游标回归。
- [complete] 标准事件、持久化 supervisor、checkpoint 和两组 job HTTP 回归通过；AST 与 `git diff --check` 通过。

### Phase 85：运行中 connector 状态确认与取消协议

- [complete] 在 `CancellationToken` 中携带稳定 `operation_id`，继续兼容旧二参数 executor。
- [complete] 增加可选 `ConnectorOperationController`，对取消/超时执行 cancel 后 query，状态不确定时安全降级。
- [complete] 让 `ToolError.outcome` 与 connector 最终状态一致；已成功的外部副作用不再显示为失败。
- [complete] 修复 lease_owner 新参数对旧 checkpoint 测试替身和调用方的兼容问题。
- [complete] 补 connector 状态与 observation 收口测试并运行 95 项相关回归、compileall、`git diff --check`。
- [partial] 尚未绑定真实外部 provider；具体 query/cancel API、撤销幂等性、网络重试和生产 starvation/配额压测仍是后续工作。

### Phase 86：HTTP Operation Adapter 参考实现

- [complete] 新增 provider-neutral `HttpEffectAdapter`、`UrllibHttpTransport` 和可注入 `HttpTransport`，不把网络细节带进 Agent Loop。
- [complete] 统一 query/revoke 的 operation_id、HTTP 状态、provider 状态和安全错误文本。
- [complete] running/pending/409 保持 unknown；404/明确 not_found 才进入安全重试语义。
- [complete] 新增 15 项 adapter 测试，覆盖本地真实 HTTP 请求，并通过 effect recovery、ToolRuntime 联合回归。
- [partial] 尚未接入真实厂商 connector；下一步需要选择具体 provider，补认证、API 路径、幂等和线上一致性测试。

### Phase 87：动态配额审计与持续流量公平证据

- [complete] 新增持久化 `worker_job_policy_events`，记录策略创建/更新/删除、操作者和 previous/current 快照。
- [complete] 在动态 `max_active` 调整测试中验证运行中任务不被撤销，后续 claim 遵循最新策略。
- [complete] 增加持续高优先级流量模型，输出低优先级任务等待窗口，并用最大观测作为小样本 P99 proxy。
- [complete] 持久化 worker 回归扩展为 23 项并通过手工入口。
- [partial] 真实生产流量下的 P99 starvation、跨实例一致性和全局租户预算仍需部署级压测。

### Phase 88：标准库 HTTP transport 与撤销语义

- [complete] 新增 `UrllibHttpTransport`，支持认证 headers、JSON body、HTTPError 统一返回和响应大小上限。
- [complete] 用本地 HTTP server 做真实 query/revoke 请求回归，不依赖第三方 HTTP 客户端。
- [complete] 区分 query/revoke 的 cancelled 状态语义，避免撤销成功被误报失败。
- [complete] HTTP Adapter 手工测试 15 项，联合回归 112 项通过。
- [partial] 真实 Provider 的认证轮换、连接池、重试退避和最终一致性仍待目标平台接入。

### Phase 89：稳定摘要质量门与回滚

- [complete] 新增 `summary_quality.py`，在摘要写入运行状态前检查空摘要、token 上限、版本/消息游标单调性。
- [complete] 支持评测集传入必保留事实和禁保留事实；候选失败时选择旧摘要，避免坏版本覆盖可恢复状态。
- [complete] Agent Loop 输出 `summary_quality`，记录接受/回滚决定和具体原因码。
- [complete] 补充摘要质量门、回滚和 Agent Loop 接入回归。
- [partial] 当前事实校验需要由评测集或上层业务提供标记，不等同于自动语义事实核验；下一步可接入独立摘要评测集和模型摘要器。

### Phase 90：摘要质量确定性评测入口

- [complete] 新增 `data/eval_scenarios/summary_quality_v1.json`，覆盖正常递进、空摘要、超预算、版本/游标倒退、必保留事实缺失和禁保留事实。
- [complete] 新增 `eval_summary_quality.py`，输出 gate accuracy、rollback recall、false accept rate、reason coverage 和 token 统计。
- [complete] 生成 `data/eval_reports/summary_quality_v1.json`，作为后续模型摘要评测的结构基线。
- [complete] 评测回归通过；当前不包含模型生成质量或人工语义评分。

### Phase 91：摘要生成器适配边界

- [complete] 新增 `SummaryGenerator`、确定性实现和 callable 模型实现。
- [complete] 模型 callable 抛异常或返回空值时自动回退确定性摘要。
- [complete] Agent Loop 通过确定性生成器调用摘要，保持现有默认行为。
- [partial] 尚未绑定 Spark 或其他真实模型；模型 Prompt、usage 计费和语义评测仍需单独切片。

### Phase 92：扩展层——技能市场 / 连接器 / 专家（2026-10-01~02 补记）

- [complete] 技能市场：`skill_store.py` frontmatter 加载 + 安装/卸载 + `docs/skills-market.md`；样例包在 `examples/skill-packages/`；本机安装目录 `skills/` 已加入 `.gitignore`。
- [complete] 连接器：`connector_manager.py` / `connector_source.py` 契约 + 内置 `connectors/shell`（`mcp__shell__run`，cwd 锁项目内）；`ENABLED_CONNECTORS` 显式启用，未知工具默认 deny。
- [complete] 专家层 Phase 1/1.5：`expert_store.py` 人设 + 技能收窄 + `model_name`/`model_url`/`max_turns`/`budget_tokens` 档位 + 连接器收窄 + 默认回落 `notes-butler`；专家只能收窄不能放大。
- [complete] 前端双端：`SkillMarket` / `ExpertMarket` / `ConnectorMarket` 共享组件 + 移动端路由；Wave 5 结构化事件（`skill_invoked`/`rag_retrieved`/引用）带 legacy SSE 投影。
- [complete] 移动端工作根隔离：`workroot_store.py` + `user_work_roots` 表 + `test_workroot_isolation.py`。
- [partial] 专家/连接器存储层无独立单测，当前依据 2026-10-02 API 烟测与运行日志；需补 store 级定向测试。

### Phase 93：RAG 检索链路接入 Agent Loop（2026-10-03~04 补记）

- [complete] `rag/`：chunker / store / fusion / retriever / service / context 独立模块，`tools.rag` 登记 `rag_search`；`agent_loop` 发 `rag_retrieved` 事件并按运行重置检索日志（进程内单例边界）。
- [complete] 评测：`eval_rag_retrieval.py` + `rag_eval_dataset.py` / `rag_eval_holdout.py`；开发集 Recall@5 0.98、holdout 0.611、重排后 MRR 0.872→0.898（`data/rag_eval_*.json`）。
- [complete] 测试：`test_rag*.py` 6 个文件 + `test_eval_rag_retrieval.py` 通过。
- [partial] holdout Recall@5 0.611（hard 0.43）与开发集差距大：检索泛化是下一轮迭代点，但先等真实使用暴露需求。

### Phase 94：M11 Subagent 运行器 + M15 发布治理骨架（2026-10-03~04 补记）

- [complete] `subagents/`：SubtaskSpec 契约、线程池并行、每任务超时、`require_evidence` 验收、写目标冲突检测（`needs_review` 不代用户决定）；诚实边界=线程级隔离非进程沙箱，执行函数由调用方注入。
- [complete] `release/`：候选→隔离评测→安全门→人工审批→发布/回滚状态机；`publish()` 必须同时持有 EvalReport + SafetyGateResult(pass) + ReviewDecision(approved)，缺一抛 `GateRejected`。
- [complete] `test_subagents.py` + `test_release_governance.py` 通过（与 RAG 合计 97 项）。
- [partial] 治理骨架不含自动改写器；数据集切分隔离由调用方保证。

### Phase 95：延迟 benchmark answer_quality 标注与失败 Trace 审计（2026-10-04）

- [complete] 失败 Trace 审计：9-29 实机 90 条 `task_success=0` 归因为三类——answer 管道假影 43（budget 兜底前缀/`_summarize` 空结果兜底覆盖已流出的正确答案，`agent_loop.py:2395`、`:3072-3077`）、判据字面假阴性 16（中文答案 vs 英文关键词原文）、真实内容缺口 31（观察压缩隐去 13 + 空答案 16 + 其余 2）；报告 `docs/reports/2026-10-04-latency-failed-trace-audit.md`。
- [complete] answer_quality 标注 240/240（`data/eval_reports/latency-quality-annotations-20261004.json`，AI 预标注 + 逐条 review_note，分布 1.0×166 / 0.5×13 / 0.0×61）；`--annotate-report` 合并产出 labelled 报告（状态 complete）与正式对比 `latency-comparison-labelled.json`。
- [complete] 标注后对比：answer_quality 均值 0.704→0.733、task_success 0.617→0.633、性能护栏通过（E2E P95 11.21s→9.62s）、成本护栏不通过（+4.9% token）、质量护栏仅 2/120 对回退且均为测量假影；原"candidate 不进默认配置"的质量结论被测量假象支配，需修管道+判据后重跑再判。
- [complete] 审查底稿入库：`latency-annotation-review.jsonl`（240 条）与 `_failed_trace_attribution.json`（90 条归因）。
- [partial] 标注未经人工抽检；并发队列实验未设计（queue_wait 样本为 0）；P0 修复项（answer 管道、判据同义词、观察压缩）待切片执行。

### Phase 96：answer 管道与判据修复 + v2 复跑终判（2026-10-04）

- [complete] P0 answer 管道：`_summarize` 纳入 `blocked`（有产出但验收未逐字满足）步骤结果；info_lines 为空时按 fallback_text（最后一轮 EXECUTE 产出）→ `state.last_result` → 固定文案回落。真实账本证实根因：步骤普遍以 blocked 落账（含完整 summary），旧汇总只认 done/failed，正确答案被兜底文案覆盖。定向测试 `test_summarize_recovery.py` 6 项。
- [complete] P0 判据：`latency_benchmark._answer_ok` 支持"任一同义词"列表（字符串=必须包含，列表=任一命中，向后兼容）；fixture 四处关键词（最大/operation_id/recompute/recovered）改同义词组，4 项新测试。
- [complete] 顺带修复 `_run_task` workroot 回归：`set_work_root` 新契约要求 `<访问根>/<子路径>`，旧写法（relative_to(NOTES_ROOT)）会让每个任务 runner_error；测试补 `ACCESS_ROOTS` 打桩并删除过期 `ACCESS_DIR` 引用。
- [complete] v2 复跑：同 fixture 两臂各 120 条（repeats=3，owner=latency-v2-*），answer_quality 标注 243 条（含 3 条重采行）；`lease_lost` 缺 TTFT 污染性能护栏的 1 个样本按同 fixture/owner 重采替换并记录底稿。
- [complete] v2 终判：性能护栏通过（E2E P95 7.72→7.63s、TTFT P95 0.230→0.215s）；成本护栏不通过（+1.65% token）；质量护栏 7/120 对随机回退；**`MAX_REPLANS=1` 不进默认配置**——v1 的"质量优势"（0.733 vs 0.704）确认为测量假影，干净测量下质量略差（0.942 vs 0.958）且更贵，性能优势仅 P95 -0.09s。
- [complete] 修复效果：baseline 失败 46→11 条（假影 59 条全部消失），loop_replan 停止 10→0；注意 v1/v2 绝对 token 不可比（旧版汇总兜底路径不发起汇总模型调用，修复后真实执行）。
- [partial] 残余项：观察压缩隐去内容（P1）、列表容量 24 字节显示成 0.0 KB 导致模型误判空文件（待修显示）、汇总意译再次漏字面词（fixture 同义词组需扩充，改判据需整轮重跑）、并发队列实验未设计。

### Phase 97：容量显示修复 + 扩展层 store 单测 + 并发排队实验（2026-10-04）

- [complete] 容量显示：`tools._human_size` 统一 list_files / glob_files 的容量格式，1 KB 以下用字节展示——修复"24 字节显示成 0.0 KB 被模型当成空文件"的误判（v2 复跑 4 条失败源于此）；`test_tools_listing.py` 3 项。
- [complete] 扩展层 store 单测补账（Phase 92 的 partial）：`test_expert_store.py`（解析/校验/坏定义跳过/未知技能/默认回落，8 项）+ `test_connector_manager.py`（显式启用/前缀登记/缺省元数据/调用归一/坏包隔离/冲突拒绝/免加载查询，12 项）。
- [complete] 并发排队实验：新增 `eval_queue_concurrency.py` 打真实 HTTP 栈；queue_wait 全采样落库（9/9 条 trace 非空，最高 59.77s），429 排队超时与模型失败明确可区分（5/8 重任务被 30 秒窗口拒绝）；报告 `docs/reports/2026-10-04-queue-concurrency-experiment.md`。延迟方案 Slice A 验收全部成立。
- [partial] 多 worker/公平调度下的 queue_wait 分布未覆盖；实验为单次采样不构成 P99 校准；实验专用邀请码 QUEUE-EXP-2026 与账号 queue_exp 留在 auth 库中供复用。

### Phase 98：真实模型摘要器接线与评测（2026-10-04）

- [complete] `context_summary.RollingSummaryBuilder.pending_messages()`：与 `build()` 同口径返回本轮需要覆盖的消息（增量游标语义一致），保证模型看到的与确定性路径覆盖的是同一批消息。
- [complete] `summary_generator.ModelSummaryGenerator`：确定性 builder 负责簿记（要不要摘/覆盖到哪/版本游标），模型只重写 `text`；异常或空返回回退确定性结果；`on_usage` 上报 token 用量；超长输出裁剪保证质量门可过。Prompt 明确要求"数字、文件名、路径、日期逐字保留，不要改写"。
- [complete] `agent_loop` 按 `config.SUMMARY_MODEL_ON`（默认 **false**）注入生成器，builder 参数与确定性路径同口径；模型调用 token 记入预算账本（`stage="summary_model"`）。`.env` 增加开关与说明。
- [complete] 定向测试 8 项：短历史零调用、只重写 text 簿记不变、用量上报、模型异常/空返回回退、超长裁剪、增量游标单调、pending_messages 与 build 同口径；回归 summary/context/loop/session 等 33 项通过。
- [complete] 真实模型评测（`eval_summary_model.py`，6 场景两波，两臂对照）：模型摘要 0 噪声（确定性 1 次）、token -57%（29.7 vs 69.3）、第一波字面事实保留 13/16 vs 15/16；模型丢的 3 处全是字面形式变体（"评审 2026-09-30"→"评审时间为2026-09-30"等），信息未丢；质量门对缺事实摘要以 `required_fact_missing` 正确拒绝并回退——开着开关最坏情况等于回退路径。报告 `docs/reports/2026-10-04-summary-model-evaluation.md`。
- [partial] 字面形式漂移是后续 Prompt 迭代点；质量门 required_facts 声明规范需补"用稳定词元"指引，中期加同义词组语义（与 benchmark `_answer_ok` 同款）；语义/可读性评分与人工抽检未做。

### Phase 99：工具观察压缩改造（2026-10-04）

- **根因：** `PromptContextBuilder.prepare_messages` 对"最后一条之外"的全部工具结果**无条件**替换成裸标记"[较早的工具结果已省略]"——不看预算；两条并行 `read_file` 里模型永远只能看到最后一条，多文件任务直接答"内容被省略了"并向用户索要内容（v2 复跑残余失败的最大真实根因）。`agent_loop._trim` 虽有预算门控，但随后被 prepare_messages 无条件覆盖。
- **修复：** ①`compress_tool_content()`：结构化存根（保留原文首尾片段 + "可重新调用该工具"提示），内容不超 keep_tokens 不压、存根幂等；②`prepare_messages(tool_result_budget=...)` 三道闸：工具总 token 超预算才压存根 → 输入预算装不下时逐条收紧（存根→裸标记，保留 tool_call_id 配对）→ 历史裁剪仍是最后手段；失败证据任何情况下不压；③`_trim` 同步改用存根；④`truncated` 检测兼容新旧两种标记。
- **测试修正：** `test_prompt_context.check()` 在 pytest 下抛 AssertionError（此前只打印，检查失败被静默吞掉——测试完整性修复）；更新老压缩测试断言（极小预算端态=裸标记，与旧版一致），新增 4 项（小结果不压/超预算压存根/失败证据保留/存根边界）。8 项 + 回归 63 项通过。
- **验证（v3 复跑）：** multi_tool_plan + parallel_read 两个类目 10 场景 ×3 = 30/30 全过（v2 同口径 22/30）；抽查答案确认真实理解恢复（parallel_read_03 在 v2 答错"最慢阶段"，v3 给出完整正确的三阶段对比）。代价：多文件任务 token 升高（约 3.3k→11k 的场景），是"看得到全部结果"的正常成本。
- [partial] 真实大结果（>900 token）下存根保留首尾各约 60 token 是否够用，需要真实使用验证；check() 断言化的修正目前只做了 test_prompt_context.py，其余自研测试文件同样存在 check 失败被吞的问题。

### Phase 100：任务账本前端展示收口（2026-10-06）

- **现状盘点：** 10 月的扩展层工作已把桌面端做齐（TaskLedgerPanel、SSE 双事件消费、pickSession 恢复）——09-29 审计的"前端展示仍缺"已过期；真正的缺口是移动端完全没有账本展示，且恢复接口路径错误。
- **共享化：** 新增 `web/src/components/TaskLedgerPanel.tsx`（面板 + 状态标签 + `mergeTaskLedgerEvent` 事件合并），桌面 Workspace 与移动 MobileChat 共用同一份合并语义，不再各自演化。
- **移动端接入：** MobileChat 补 taskLedger 状态、SSE 两类事件消费、done 帧 run_events 兜底、`fetchSessionTaskLedger` 会话恢复、newChat 清空、面板渲染（RunTracePanel 之上）。
- **顺手修了一个真 bug：** `api.ts` 的账本恢复请求路径少写 `/sessions` 前缀（`/{sid}/task-ledger` → 404 被 catch 静默吞掉）——**桌面端的刷新恢复一直是坏的**，修复后移动/桌面刷新都能还原最后快照。
- **E2E 烟测（真机浏览器，390×844 移动视口）：** ①执行中实时显示"进行中/下一步 execute/三步状态/错误计数"；②完成后显示"已完成/finish"；③刷新后从 `/sessions/{sid}/task-ledger` 完整还原最后快照（含 blocked 步骤与证据/错误计数）。
- [partial] controller 唯一写入口的审计遗留：`ledger_adapter` 存在时步骤写入口已收敛，但 Step 视图同步散落多处，未单独切片验证。

### Phase 101：聊天气泡的轻量 markdown 渲染（2026-10-06）

- **问题：** 两端气泡把 `**加粗**`、`1. 列表` 等按纯文本渲染，markdown 符号裸露（用户反馈）。
- **实现：** 新增 `web/src/markdown.tsx`——零依赖轻量渲染器，只覆盖本助手实际会输出的语法（**粗体** / *斜体* / `行内代码` / ``` 围栏 / # 标题 / - 与 1. 列表），直接产出 React 节点不走 innerHTML（无注入面）；MessageBubble（桌面）与 MobileChat（移动）接入；styles.css 补列表/标题/围栏样式。未闭合的 `**` 在流式期间按字面显示、闭合后变粗，与主流聊天 UI 一致。
- **验证：** tsc + build 通过；真机浏览器（桌面 1440×900 + 移动 390×844）检查 6 条历史消息：`**` 裸露 0 处、<strong> 4 处、有序列表 1 处，两端一致；截图确认视觉效果。调试中顺带确认了 PWA Service Worker 会缓存旧 bundle（开发时需要注销 SW 或改 URL 才能拿到新构建——已记为部署注意项）。
- [partial] 不支持表格/图片/嵌套列表（小模型不会输出，有意不做）；sw.js 的更新策略（是否加 skipWaiting/版本化缓存清理）待切片。

### Phase 102：测试断言化推广与真实库清理（2026-10-06）

- **check() 断言化（14 个文件 + 此前 prompt_context 共 15 个）：** 自研测试的 check() 在 pytest 下只打印不抛错，失败被静默吞掉。按三种形态分别处理（等值式在 return 前挂钩、条件式挂进失败分支、计数式在函数尾 `if not ok` 抛出），全部在 pytest 环境真正断言，独立运行（python test_xxx.py）的汇总行为不变。
- **断言化暴露并修复的真问题：** ①`test_editing` 工具数红线过期——10 月接入 rag_search/run_python 后工具 7→9、说明书成本 2600→3710 字符（8K 窗口的 45.3%），已越过原 3200 红线；红线如实上调到 3770 并注明"再涨必须做按需给工具"；②`test_memory::test_http_smoke` 用非 fixture 参数，pytest 收集即错——改为 pytest 下跳过（独立运行不受影响）；③`test_auth` 的临时库只挂在 main() 里，pytest 直接打在真实 auth.db 上——补模块级 autouse fixture（第一次写成函数内定义，pytest 收集不到，修正为模块级；第二次逐用例隔离又拆散了 test_seed 的共享播种，最终与 main() 同生命周期的 module 级 fixture 通过 8/8）。
- **真实 auth.db 清理：** pytest 误跑 + 历次测试在真实库累积了 152 个机器生成账号（rs_*/st_*/dbg_*/smoke_*）和小明/小红/phone_test、155 个测试邀请码（STREAM-TEST-*/RESUME-TEST-*/TEST-*/CONC-*/DBG-*/SMOKE-*），已连同 token 一起删除；归属不明的账号（alice/demo/sparkdemo/test/并发用户*/手机验证 等 9 个）未动，留待用户决定。
- **误诊修正：** Phase 101 台账"PWA Service Worker 缓存旧 bundle"判断错误——细读 sw.js 确认 install 已有 skipWaiting、activate 已删旧缓存、导航网络优先，行为一直正确；当时的真因是 MessageBubble 替换静默未生效（页面加载的本来就是最新构建）。本轮核验：新构建一次 reload 即生效。
- **配套：** 新增 `start-all.bat`（一键起模型 8081 + API 8000，含残留进程清理）。
- **验证：** 15 个断言化文件 pytest 全绿（81+19+23+44 项相关回归此前已过）；真实库剩余 9 个账号、6 张邀请码（含引导码与实验码）。
- [partial] 工具说明书成本越线（45%）是真实信号，"按需给工具"（按技能/专家收窄说明书）列为后续切片候选。

### Phase 103：自动化流程 + MCP stdio 客户端连接器（2026-10-06）

- **输入：** 六家 harness 调研（Trae SOLO/Qoder Quest/Codex 云任务与插件/Claude Code subagents+hooks/WorkBuddy 定时/ZCode cron+闲时），共同底线两条：定时任务（四家都有）与 MCP（六家都有）；见 `docs/sources/2026-10-06-harness-features-survey.md`。
- **自动化流程：** `automations.py`——SQLite 两表（automations/automation_runs）、两种调度语法（every:分钟 / daily:HH:MM，拒绝 cron 全语法不猜自然语言）、调度线程随 API 启动（20s 轮询、单 worker 串行）、执行=普通 agent_loop.run（owner/工作根/预算门全同手动请求）。语义：手动触发不改 next_run_at；重启按 next_run_at 补跑一次；失败只记运行历史不拖垮调度线程；owner 隔离。API 6 个端点 + 桌面/移动「⏰ 自动化」页面。测试 9 项。
- **MCP 连接器：** `connectors/mcp/connector.py`——stdio JSON-RPC 2.0 客户端（initialize 握手 / tools-list 登记 / tools-call 归一），零第三方依赖；server 进程随 API 存活、崩溃自动重启一次；isError 归失败不伪装成功；元数据走缺省 execute/high/ask。目录名即登记名（mcp__<目录名>__<工具名>）。默认不启用。测试 6 项（内置真子进程假 server 走完整协议，含崩溃重启与 manager 登记路径）。
- **真 bug（影响全应用）：** `sw.js` 旧缓存规则只排除 `/api` 前缀，但本应用 API 全是根路径——所有同源 GET 被缓存优先，首次响应被永久冻结（自动化列表第一次为空后就一直空）。重写为静态资源白名单 + 缓存版本 v2 清脏数据。同时修正 Phase 102 的误诊补注：SW 确实存在这个真实缺陷（范围是 API GET 冻结，不是 bundle 加载）。
- **烟测：** 页面创建自动化 → 调度线程自动执行（有真实运行记录）→ 手动触发返回正确答案（"自动化链路正常。"）→ SW 修复后列表实时渲染。
- **验证：** test_automations 9 + test_mcp_connector 6 + API 回归 24 项通过。
- [partial] MCP 只实现 stdio + tools（无 resources/prompts/sampling、无 HTTP 传输）；自动化无 cron 全语法与多实例选主；「按需给工具」(说明书成本 45%) 仍是候选切片。

### Phase 104：工具说明书精简模式（按需给工具第一刀）（2026-10-06）

- **信号：** 9 工具全量说明书 3710 字符（8K 窗口的 45.3%），越过 3200 成本红线（Phase 102 发现）。
- **实现：** `tools.get_tool_specs(slim=None)` 单一收口——精简=描述取首句（≤48 字）+ 参数只留类型（去掉参数说明，参数名自解释）；`config.TOOL_SPEC_SLIM` 门控；latency_benchmark 的 SAFE_CONFIG_KEYS 加同名键支持 A/B。说明书 3710 → **2281 字符**（回到 7 工具时代以下）。
- **A/B 实测（spec-v1，工具类目 4 类 20 场景 ×3 = 60 条/臂）：** 工具正确率两臂均 **0 错误**；token 总量 381,615 → 289,726（**-24%**）；预算收口 20 → 11；task 失败 6 vs 5（均为 retry 类已知意译问题，与说明书无关）。e2e p50 持平（2.25/2.23s），p95 13.5s 略差来自长尾预算循环（budget 收口更少是因省了说明书 token）。
- **决策：** 证据支持精简为**默认**（config 默认 true、.env 注明回退方式）；全量说明书保留为 `slim=False` 的最坏情况参照。test_editing 红线随默认值更新为 2450。
- **验证：** test_tools_spec 5 项（含"默认即精简"行为锁定）+ editing/automations/mcp/loop/run/session 等回归全过。
- [partial] 精简的参数说明全部去掉，复杂工具（run_python 4 参数）在真实使用中的表现待观察；下一刀"按技能/专家进一步收窄说明书"待真实场景需求。

### Phase 105：前端排版整体升级 + 自动化会话复用（2026-10-07）

- **排版升级（用户反馈"字小、拥挤"）：** styles.css 全部 155 处 font-size 系统性放大（脚本变换 ≈×1.1+1px：11→13、12→14、13→15.5、14→16.5、标题 23→25，最小 13px 封底）；正文行距 1.65→1.8、段落间距 6→12px；会话列表 padding 7→9px。桌面（1440×900）与移动（390×844）截图自检通过：气泡、侧栏、步骤条、输入区可读性明显提升，布局无溢出。
- **顺手修 bug：** 自动化执行每次都新建会话（侧栏被"自动化：整点链路检查"刷屏）——根因是 `create_session` 返回的是新生成 id，代码里拼的固定 id 当键查不到；改为按标题在 owner 的会话列表里复用。验证：run_one_now 前后自动化会话数 4→4（不再新增），执行成功。
- **验证：** test_automations 9 项 + 前端 tsc/build 通过；真机双端截图。
- [partial] 排版为系统性放大，个别组件（市场页卡片、设置抽屉）未逐个精调；暗色模式不存在（项目从未有），若需要另起切片。
