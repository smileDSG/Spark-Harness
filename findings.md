# 研究发现

## 当前已知

- 用户已登录优课达课程页面。
- 目标课程为“从 0 到 1 实现 AI Coding 工具”，课程列表显示共 10 章，进度 72%。
- 同一工程实战阶段还存在“RAG 实战指南”和“Skill Engineering：沉淀你的技能”。
- 页面可访问课程目录，但“去学习”链接在当前页面没有直接改变 URL；需要通过页面交互继续定位章节/播放内容。

## 待确认

- 三门课程每章的具体标题、代码示例和作业要求。
- 当前 harness 的运行入口、模型适配方式、工具调用协议、状态持久化和 Web 界面之间的真实调用链。
- 当前目录是否位于 Git 工作树根目录，或只是工作树中的子目录。

## 当前 harness 代码地图

- `model_client.py`：唯一模型连接器，统一非流式/流式响应、工具调用碎片拼装、超时与降级。
- `tools.py`：7 个文件原语工具和注册表；包含路径沙箱、读写边界、错误回喂、写前 guard 预留。
- `agent_loop.py`：请求内控制器，支持 direct/react/plan 三档、PLAN/EXECUTE/REFLECT/REPLAN/FINISH/ASK_USER 六类动作、双预算、卡死检测、步骤上下文压缩。
- `session_store.py`：SQLite 会话与消息，历史回放只保留用户/助手正文，并按 owner 隔离。
- `reflexion.py`：跨请求经验本，当前是关键词召回的成功/失败教训，不是语义 RAG。
- `tracer.py`：旁路 trace 数据，记录请求汇总和工具事件，可按 SQL 统计。
- `eval_tasks.py` + `eval_runner.py`：已有 9 道任务型评测，其中 T8/T9 已预留脚本执行能力但当前会跳过。
- `web/`：React/Vite 工作台，已有 SSE 过程事件显示、会话列表、工具调用元信息和 trace 链接。

## 明确缺口

- 当前没有独立的文档摄取、切片、索引、召回、重排或引用校验模块；`search_files` 是关键词扫描，不能承担知识库协议。
- 当前没有独立的 Skill 目录、Skill manifest、触发/选择规则、版本/测试/发布生命周期。
- `agent_loop.py` 仍直接依赖 `tools`、`reflexion` 和 prompt 常量；新增 RAG/Skill 若继续直接塞入这里，会扩大控制器职责。
- `_pre_write_guard()` 只有预留，没有真正的写操作审批/恢复协议。
- trace 已有结构，但尚未把检索命中、Skill 版本、引用来源、评测样本等作为一等事件记录。

## 课程页面访问情况

- 课程中心已确认登录并显示三门目标课程：AI Coding 10 章、RAG 实战指南 10 章、Skill Engineering 10 章。
- 浏览器中已经存在多个课程章节标签页，标题可确认 AI Coding 至少已打开第 1、5、8 章页面。
- 当前浏览器自动化连接在绑定这些已存在章节标签页时持续返回 `SyntaxError: Unexpected token ':'`；按规划技能的三次失败规则，暂不通过绕过浏览器的方式抓取页面，也不把未读取的章节细节伪装成已确认事实。
- 因此方案中的课程映射先采用三门课程对应的通用工程主线，具体章节标题/代码示例需在浏览器连接恢复后再补进本文件。

## 验证基线

- `python -X utf8 eval_runner.py --self-test`：判卷自检通过；T8/T9 因 `run_python` 尚未注册而自动跳过。
- `python -X utf8 test_loop.py --only-a`：76/76 通过。
- `python -X utf8 test_tools.py`：工具层自检完成，路径越界、重复写入、缺参、未知工具和文件大小限制均有输出。
- `python -X utf8 test_stream.py`：49/49 通过。
- 不带 `-X utf8` 的 Windows 默认编码会在 `eval_runner.py` 输出勾号时触发 `UnicodeEncodeError`；这是测试命令环境问题，不是本轮业务回归结论。
