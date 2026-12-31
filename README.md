# Spark-Harness

> 面向消费级显卡的**零框架手写端侧 Agent Harness**：不依赖 LangChain/LlamaIndex，亲手搭齐模型连接、三层零浪费调度、权限与审批门禁、CAS 断点恢复、混合 RAG 与防泄漏评测闭环，数据不出设备、离线可验证。

![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python: 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)
![Offline Tests](https://img.shields.io/badge/pytest-609%20passed-brightgreen.svg)
![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF.svg)

| 登录门禁（邀请码准入） | 工作台界面 |
| :---: | :---: |
| ![登录页](docs/assets/login.png) | ![工作台](docs/assets/workspace.png) |

---

## 一、核心工程架构

```text
          [ React + Vite PWA / CLI / HTTP API ]
                            │  Bearer Token + X-Request-ID
                            ▼
  ⑦ 入口与门禁层  src/main.py · auth_store.py · worker_supervisor.py
                  邀请码并发防超发 · owner 会话隔离 · 单卡排队/取消
                            │
       ┌────────────────────┼────────────────────┐
       ▼                    ▼                    ▼
 ④ 记忆/断点恢复      ③ 循环与上下文       ⑥ 黑匣子观测与治理
 session/memory       agent_loop.py        tracer.py · run_events
 checkpoint_store     prompt_context.py    SSE 断线缓冲
 effect_recovery      direct/react/plan    release/ 审批回滚
                      三层零浪费调度器
                            │
            ┌───────────────┴───────────────┐
            ▼                               ▼
 ② 工具/安全/检索层                  ① 模型连接层
 tools.py（9 工具+路径沙箱）         model_client.py · stream_collector
 capability_registry + approval_gate 唯一接触本地推理服务
 python_runtime（超时强杀进程树）    读超时仅重试1次，写操作绝不重试
 src/rag/（BM25+可选ONNX自适应融合）
```

> 详细架构时序、安全不变量与 **面试 4 条核心主链导读** 见 [`docs/architecture.md`](docs/architecture.md)；模块速查见 [`docs/MAP.md`](docs/MAP.md)（≤ 100 行）。

---

## 二、目录结构（干净分层）

```text
Spark-Harness/
├── src/                # 核心运行时代码（45 模块 + rag / schemas / release / subagents）
├── tests/              # 自动化离线 pytest 套件（零模型、零网络）
├── evals/              # 核心评测（Agent 考卷 / RAG 50 题开发集 / 留出集 / 负例集）
│   └── research/       # 专项研究实验（LoCoMo 长对话记忆 / 中文时序理解）
├── tools/              # verify_arch.py 棘轮门禁 + manual_checks/ 真机手工脚本
├── connectors/         # 可插拔外部连接器（默认不启用，安全默认）
├── experts/            # 专家定义（人设 + 允许工具收窄）
├── examples/           # 技能包示例（daily-digest）
├── notes/              # 演示用虚构笔记语料（RAG 50 题基准对应）
├── web/                # React + TypeScript + Vite 前端（PWA）
├── docs/               # MAP / architecture / RUNBOOK / spec / ADR / tasks / assets
├── Dockerfile          # 非 root 容器镜像（内置 /health 健康检查）
├── docker-compose.yml  # 一键挂载 notes 与 data 启动
└── pyproject.toml      # PEP 621 打包、pytest 与 ruff 规则
```

---

## 三、本轮离线实测成绩单

> 以下数字均来自本仓 **无本地 GPU / 零 API 费用** 的实测输出（2026-12-31，Windows + Python 3.12）：

| 检查项 | 命令 | 实测结果 |
| :--- | :--- | :--- |
| 静态语法与未定义符号 | `ruff check src tests evals` | **All checks passed (0 errors)** |
| 架构卫生与棘轮门禁 | `python tools/verify_arch.py` | **ERROR=0**（77 个存量超标文件锁入棘轮基线，只减不增） |
| Agent 判卷逻辑自检 | `python evals/eval_runner.py --self-test` | **通过（含“嘴上说改好但文件未动必判 ✗”反例）** |
| RAG 指标计算自检 | `python evals/eval_rag_retrieval.py --self-test` | **通过** |
| 离线全量 pytest 套件 | `RAG_VECTOR=off python -B -m pytest -q` | **609 passed, 1 skipped (live), 0 failed**（124s） |

### RAG 50 题开发集实测（`python evals/eval_rag_retrieval.py`，纯词法快路径）

| 策略 | Recall@5 | MRR | 多 gold 全中率 | 备注 |
| :--- | :---: | :---: | :---: | :--- |
| **no-RAG 对照（纯字面扫描）** | `0.0000` | — | — | 对同义改写问句几乎失灵 |
| **v1 lexical（BM25，生产默认）** | **`0.9400`** | **`0.8340`** | **`0.9200`** | easy `0.875` / medium `0.9583` / hard `0.9444` |
| 短语路（连续子串） | `0.7200` | `0.6408` | — | 仅辅助对照 |
| RRF 混合（词法+短语） | `0.8400` | `0.7780` | — | **诚实负结论：不如纯 BM25，未接生产** |

*(可选 P4 向量路 `bge-small-zh-v1.5` ONNX 为“词法弱才补位”自适应融合，缺依赖或权重时自动退回纯 BM25，零报错。)*

---

## 四、3 行命令快速验证与启动

### 1. 无模型离线验收（推荐新读者先跑这组）

```bash
pip install -e ".[dev]"

# Windows PowerShell（Linux/macOS 用 RAG_VECTOR=off PYTHONPATH=src:evals:evals/research）
$env:RAG_VECTOR = "off"; $env:PYTHONPATH = "src;evals;evals/research"
ruff check src tests evals; python tools/verify_arch.py; python -B -m pytest -q
```

### 2. 启动本地服务（需 OpenAI 兼容本地推理服务，如 llama.cpp / Ollama / vLLM）

```bash
cp .env.example .env      # 按需填写 MODEL_URL
PYTHONPATH=src uvicorn main:app --host 127.0.0.1 --port 8000
```

### 3. Docker 启动

```bash
cp .env.example .env
docker compose up --build -d
curl -i http://127.0.0.1:8000/health
```

> 更多细节与 30 秒排错表见 [`docs/RUNBOOK.md`](docs/RUNBOOK.md)。

---

## 五、诚实边界与已知限制

- **离线验证 ≠ 真机端到端质量**：本轮 CI 与 `pytest` 验证的是工程壳、调度状态机、权限拦截、CAS 恢复、RAG 检索/门控与自检；端到端 `evals/eval_runner.py` 需另起本地 4B 模型服务实测。
- **可选向量路默认无权重**：仓库不含 95MB ONNX 权重，默认按 `RAG_VECTOR=auto` 自动退回纯 BM25。
- **前端未在本轮联网重建**：`web/` 保留源码但本轮未执行 `npm install && npm run build`。
- **已知工程债（见 `docs/INBOX.md`）**：登录凭证当前存 `localStorage`（产品化需换 `httpOnly` Cookie + CSRF）；`src/` 内部仍为扁平 45 文件（已用棘轮基线锁死，后续按领域渐进拆分）。
- **核心模块导读**：[`docs/MAP.md`](docs/MAP.md) · [`docs/architecture.md`](docs/architecture.md) · [`docs/product/spec.md`](docs/product/spec.md) · [`docs/adr/0001-enterprise-restructure.md`](docs/adr/0001-enterprise-restructure.md) · [`evals/README.md`](evals/README.md)

## License

[MIT](LICENSE) © 2026 smileDSG
