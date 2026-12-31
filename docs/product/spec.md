# 产品规格说明（Spec）— Spark-Harness

- **定位**：面向本地消费级显卡（如 RTX 4060 8GB）的**零框架端侧 Agent Harness**，在数据不出设备的前提下，把本地小模型包装为可控、可观测、可恢复、可评测的笔记与任务助手。
- **目标用户**：希望离线使用本地 LLM 工具的个人开发者，以及关注 Agent 工程可靠性、RAG 评测治理与端侧推理约束的学习者/面试官。

## MVP 范围与核心能力
- 本地 OpenAI 兼容模型接入（流式 SSE、超时/重试幂等区分、单卡排队与取消）。
- 三层零浪费循环控制、上下文预算压缩、滚动摘要质量门与跨会话经验本。
- 路径沙箱工具集 + 受限 Python 执行沙箱 + 能力注册与审批决策层。
- SQLite 混合 RAG（BM25 + 可选 ONNX `bge-small-zh-v1.5` 自适应融合）+ 拒答门 + 引用溯源。
- 邀请码准入登录、按 `owner` 隔离的会话/文件浏览、黑匣子 Trace 与断点恢复。

## 明确不做（No-Gos）
- 不引入重型通用 Agent 框架（LangChain 等）或分布式集群（K8s / Milvus / Redis）。
- 不做真多智能体自由辩论（`subagents/` 仅作契约与线程级受限实验）。
- 不把模拟/离线测试包装成真实 GPU 吞吐或开放域质量结论。

## EARS 安全与质量红线
- **When** 未携带有效 Bearer Token 请求受保护业务接口时，**the system shall** 返回 `401`。
- **When** 用户尝试访问不属于自己的 `session_id` 时，**the system shall** 返回 `404`。
- **When** 工具参数包含 `../`、盘符越界或非白名单后缀时，**the system shall** 拒绝执行并返回可读错误（零磁盘副作用）。
- **When** `strict` 策略下遇到写/执行工具或未知能力时，**the system shall** 触发 `ApprovalRequest` 或 `ApprovalDenial`（不直接调用底层函数）。
- **When** 可选向量依赖或 ONNX 模型缺失时，**the system shall** 自动优雅退回纯词法检索而不崩溃。

## 验收口径
- 离线工程门禁：`ruff check src tests evals`、`python tools/verify_arch.py`、`python -B -m pytest -q`、双评测器 `--self-test` 全部退出码 `0`。
- 检索基线：50 题开发集 Recall@5 与 MRR 显著优于纯字面 no-RAG 基线（真实数值见 `README.md`）。
