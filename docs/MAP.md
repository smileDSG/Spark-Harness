# Spark-Harness 活体连线图（MAP）

> 原则：严格 ≤ 100 行。改路由、表、核心模块或评测入口时必须同步本表。

## 1. 根目录与配置
| 路径 | 职责 | 关键约束 |
| :--- | :--- | :--- |
| `src/config.py` | 全局配置与 `PROJECT_DIR` | 优先级：`os.environ > .env > 默认值` |
| `src/main.py` | FastAPI 入口、`X-Request-ID`、CORS、SSE、`/preview`、托管 `web/dist` | 单卡排队并发由 `WorkerSupervisor` 管控 |
| `src/run.py` | 本地 CLI/服务启动辅助入口 | 支持局域网二维码（编码异常降级） |
| `src/errors.py` | 统一中文错误文案与异常缩写 | 禁止把底层堆栈直接返回给前端 |

## 2. 核心 Harness 内核（`src/`）
| 域 | 模块 | 关键职责与连线 |
| :--- | :--- | :--- |
| ① 模型层 | `model_client.py` · `stream_collector.py` · `agent_stream.py` | 唯一接触 OpenAI 兼容模型接口；流式 SSE 增量拼装；幂等区分 |
| ② 工具与安全 | `tools.py` · `capability_registry.py` · `approval_gate.py` · `tool_runtime.py` · `python_runtime.py` | 9 个内置工具 + 路径沙箱 + `legacy/strict` 权限策略 + 审批决策 + 受限 Python 超时强杀 |
| ③ 循环与上下文 | `agent_loop.py` · `run_state.py` · `runtime_context.py` · `budget.py` · `task_ledger.py` · `prompt_context.py` · `context_policy.py` · `context_summary.py` · `summary_generator.py` · `summary_quality.py` | `direct/react/plan` 路由、三层零浪费调度器、双预算检查、外部内容包裹防注入、KV 前缀指纹、滚动摘要质量门 |
| ④ 记忆与知识 | `session_store.py` · `reflexion.py` · `memory_store.py` · `memory_writer.py` · `knowledge_store.py` · `citation_grounding.py` | 会话按 `owner` 隔离、纯 SQL 错题本、长期记忆检索与审核写回、引用溯源审计 |
| ⑤ 恢复与调度 | `checkpoint_store.py` · `effect_recovery.py` · `http_effect_adapter.py` · `worker_supervisor.py` · `automations.py` | CAS 断点存储、租约心跳、副作用查证防重放、持久化 Worker 队列与取消 |
| ⑥ 观测与治理 | `tracer.py` · `trace_cli.py` · `run_events.py` · `run_event_buffer.py` · `release/` · `schemas/` | 旁路 trace 落盘（不拖垮主流程）、标准化 RunEvent/SSE 断线缓冲、发布审批回滚状态机 |
| ⑦ 门禁与扩展 | `auth_store.py` · `workroot_store.py` · `skill_store.py` · `expert_store.py` · `connector_manager.py` · `connector_source.py` · `subagents/` | 邀请码并发防超发、PBKDF2 密码、Token 鉴权、技能/专家/连接器显式白名单加载 |

## 3. RAG 检索子包（`src/rag/`）
`service.py`（唯一门面）→ `ingest.py`（排除规则+增量 hash）→ `chunker.py`（句子主切+overlap）→ `store.py`（SQLite）→ `retriever.py`（BM25）/ `scoring.py`（共享打分原语）/ `phrase.py` / `embedder.py` + `vectors.py`（可选 ONNX 向量路）→ `fusion.py`（自适应融合）→ `context.py`（引用与拒答门）。

## 4. 核心 API 路由（`src/main.py`）
- **免登录**：`GET /health`、`POST /auth/register`、`POST /auth/login`、`POST /auth/logout`、`GET /preview/{token}`
- **鉴权业务**：`GET /auth/me`、`GET /auth/invites`（管理员）、`POST /ask`、`POST /agent`、`POST /agent/stream`、`POST /agent/jobs`、`GET/POST /jobs/{id}*`、`GET/POST /runs/{id}*`、`GET /skills*`、`DELETE /skills/{id}`、`GET /experts`、`GET/POST /plugins*`、`GET /connectors`、`GET/POST/PATCH/DELETE /automations*`、`GET /sessions*`、`GET/POST/DELETE /memories*`、`GET/POST/PUT/DELETE /knowledge*`、`GET /traces*`、`GET/POST /api/notes*`、`GET/POST /api/files*`、`GET/POST /api/workroot`、`POST /api/preview`

## 5. SQLite 数据表（运行态落盘 `data/`，已 gitignore）
- `data/auth.db`：`users`、`invite_codes`、`auth_tokens`
- `data/assistant.db`：`sessions`、`messages`、`traces`、`trace_events`、`reflexion`、`checkpoints`、`memory`、`knowledge`、`automations`
- `data/rag.db`：文档元数据、切块、词频/倒排索引、向量缓存

## 6. 评测、测试与门禁入口
- `tests/`：离线 `pytest` 全量套件（`tests/conftest.py` 自动隔离连接器全局态）
- `evals/`：`eval_runner.py`（端到端考卷+`--self-test`）、`eval_rag_retrieval.py`（50 题开发集+`--gate`/`--self-test`）、`rag_eval_holdout.py`、`rag_eval_negatives.py`
- `evals/research/`：LoCoMo 与中文时序专项实验脚本（冻结数据位于 `data/eval_scenarios/`）
- `tools/`：`verify_arch.py` + `arch_boundaries.py` + `arch-baseline.json`（棘轮门禁）；`probe_tools.py`、`manual_checks/`（需真机服务）
