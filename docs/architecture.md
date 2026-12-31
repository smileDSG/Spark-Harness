# Spark-Harness 架构说明与面试 4 主链导读

## 1. 整体分层架构

```text
          [ React + Vite PWA / CLI / HTTP API 客户端 ]
                               │  Authorization: Bearer <token> + X-Request-ID
                               ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│ 入口与准入层（src/main.py · auth_store.py · worker_supervisor.py）            │
│ · 邀请码并发防超发注册 · PBKDF2 密码 · owner 会话隔离 · 单卡排队/取消          │
└───────────────────────────────────────┬──────────────────────────────────────┘
                                        │
        ┌───────────────────────────────┼───────────────────────────────┐
        ▼                               ▼                               ▼
┌───────────────────┐     ┌──────────────────────────┐     ┌───────────────────┐
│ 会话/记忆/断点层   │     │ 循环控制器与上下文层      │     │ 黑匣子观测层       │
│ session_store.py  │◄───►│ agent_loop.py            │────►│ tracer.py         │
│ memory_store.py   │     │ prompt_context.py        │     │ run_events.py     │
│ checkpoint_store  │     │ context_policy/summary   │     │ run_event_buffer  │
│ effect_recovery   │     │ · direct / react / plan  │     │ · 旁路落盘不拖垮   │
└───────────────────┘     │ · 三层零浪费调度器        │     │ · SSE 断线重放     │
                          └────────────┬─────────────┘     └───────────────────┘
                                       │
              ┌────────────────────────┼────────────────────────┐
              ▼                                                 ▼
┌──────────────────────────────────────────┐     ┌────────────────────────────┐
│ 工具、权限与检索层                        │     │ 模型连接层                  │
│ tools.py（9 工具 + 路径沙箱）             │     │ model_client.py            │
│ capability_registry + approval_gate      │     │ stream_collector.py        │
│ python_runtime.py（超时进程树强杀）       │     │ · 唯一接触本地推理服务      │
│ src/rag/（BM25 + 可选 ONNX 自适应融合）   │     │ · 幂等区分：写操作不自动重试│
└──────────────────────────────────────────┘     └────────────────────────────┘
```

## 2. 一次典型请求与失败降级时序

```mermaid
sequenceDiagram
    participant U as 用户/前端
    participant M as main.py (鉴权+排队)
    participant L as agent_loop.py
    participant G as CapabilityRegistry + ApprovalGate
    participant T as tools.py / rag / model_client
    participant S as SQLite (session/trace/checkpoint)

    U->>M: POST /agent/stream (Bearer token)
    M->>M: 分配/透传 X-Request-ID，校验 token
    alt 未登录或队列满载
        M-->>U: 401 未授权 / 429 排队超时
    else 通过门禁
        M->>L: 加载 owner 会话历史与经验本，启动循环
        L->>L: 规则判档 (direct / react / plan) + 构造 PromptContextPack
        loop 执行步骤 (受时间/Token 双预算约束)
            L->>T: 调用模型 (读超时最多重试1次；写操作绝不重试)
            L->>G: 校验工具能力与风险策略
            alt 需人工确认或越权拒绝
                G-->>L: ApprovalRequest / ApprovalDenial (工具零执行)
            else 放行
                L->>T: 执行工具 (路径白名单 / Python 超时强杀)
                T-->>L: ToolObservation (外部内容包裹防注入)
            end
        end
        L->>S: 存档会话、经验与 Trace (旁路异常不打断返回)
        M-->>U: SSE 事件流 + done 终态
    end
```

## 3. 核心工程不变量（Safety Invariants）
1. **服务端唯一信任边界**：鉴权、`owner` 会话隔离、文件后缀与路径白名单均在服务端执行；客户端与模型参数不能决定 `owner`、`workspace` 或权限策略。
2. **工具说明 ≠ 执行权限**：`ToolSpec` 描述“怎么调”，`Capability` + `ApprovalGate` 决定“准不准调”；拒绝或未知工具**绝不进入底层函数**。
3. **调度器开销 < 省下的开销**：优先用硬规则与可观测事实（布尔成功、`tool_calls > 0`）选动作，仅解析失败时才问模型兜底。
4. **观测旁路隔离**：`tracer.py` 与 `reflexion.py` 的读写异常全部兜底记录，禁止因观测组件故障拖垮主流程。
5. **诚实评测隔离**：开发集、负例集与留出集（`evals/rag_eval_holdout.py`）物理分文件；冻结数据集统一 LF 换行并做 SHA-256 校验。

## 4. 给作者的 15 分钟导读：面试只讲这 4 条核心主链
如果你隔了几个月忘记细节，不用通读 49 个文件，只按这 4 条线抓重点即可脱稿应对 90% 的深挖提问：

1. **主链 A｜三层零浪费调度 + 双预算熔断**（入口：`src/agent_loop.py`、`src/prompt_context.py`）
   - 核心亮点：为什么不用每轮都问 Meta-Controller？为什么不用小模型自报 `confidence`？如何靠 `stable_prefix_fingerprint` 保护 KV Cache 前缀？如何用 `<external_content>` 包裹外部检索防注入？
2. **主链 B｜权限边界 + 审批挂起 + 断点防重放**（入口：`src/capability_registry.py`、`src/approval_gate.py`、`src/checkpoint_store.py`、`src/effect_recovery.py`）
   - 核心亮点：“审批拒绝（工具没跑）”与“执行失败（工具跑崩）”为何必须区分？进程中断重启后，带副作用的工具为什么先查证结果（`effect_recovery`）而不是盲目重试？
3. **主链 C｜中文混合 RAG + 拒答门 + 诚实负结论**（入口：`src/rag/service.py`、`src/rag/scoring.py`、`src/rag/fusion.py`）
   - 核心亮点：为什么不用绝对 BM25 分数做拒答门，而用 IDF 覆盖置信度？为什么向量路改为“词法弱才补位”的自适应融合（留出集抓住了全量融合回退问题）？缺 ONNX 模型时如何零报错自动退回纯词法？
4. **主链 D｜防泄漏评测与离线门禁**（入口：`evals/eval_runner.py`、`evals/eval_rag_retrieval.py`、`evals/rag_eval_holdout.py`、`evals/rag_eval_negatives.py`）
   - 核心亮点：为什么判卷要“查真实磁盘文件而不听模型嘴上说”？如何用 `--self-test` 反向验证判卷器自己？为什么把 `off_domain` 和 `near_miss` 负例分开测？
