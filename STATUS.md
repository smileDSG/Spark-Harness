# STATUS.md — Spark-Harness 项目状态卡

- **当前档位**：`L3 企业级 / 简历标杆`（分支：`feat/enterprise-restructure`，基于 `origin/sjl-dev`）
- **最近更新**：2026-12-31
- **离线基线**：`pytest` **609 passed, 1 skipped, 0 failed** · `ruff` **0 errors** · `verify_arch.py` **ERROR=0** · RAG 50 题 BM25 **Recall@5=0.94 / MRR=0.834**（no-RAG=`0.0`）

## 刚完成
- 从 `origin/sjl-dev` 切出重构分支，清理 `artifacts/`（误入的 CareerSim 产物）、`docs/obsidian/.obsidian/`、`notes/_latency_benchmark/`、3 份书稿草稿与根目录过程杂物。
- 移除 Git 追踪的 `.env`（已核查不含公网 API Key），补齐 `.env.example`、`.gitattributes`（锁定 LF 防止 Windows CRLF 破坏冻结 JSON 的 SHA-256）、`.gitignore` 与 `.cursorignore`。
- 完成零断链分层归位：`src/`（核心运行时 + `rag/`/`schemas/`/`release/`/`subagents/`）、`tests/`（离线 `pytest` 套件）、`evals/`（核心评测）、`evals/research/`（LoCoMo/中文时序研究实验）、`tools/`（门禁脚本 + `manual_checks/`）、`docs/assets/`（界面截图）。
- 升级 `src/config.py`（环境变量优先 > `.env` > 默认值，`PROJECT_DIR` 指向仓库根，去除硬编码个人盘符路径），为 `src/main.py` 增加 `X-Request-ID` 响应头中间件。
- 隔离 `tests/test_loop.py` 真机联调（需显式 `SPARK_RUN_LIVE_TESTS=1`），防止 `pytest` 静默调用本地模型并污染 `notes/计划.md`。
- 补齐 `pyproject.toml`、`LICENSE`（MIT）、`Dockerfile`、`docker-compose.yml`、`.github/workflows/ci.yml`、`tools/verify_arch.py` + `tools/arch-baseline.json` 与全套活体文档。

## 当前未覆盖 / 待确认
- **前端构建**：待本地安装 `web/node_modules` 后核验 `npm run build`（本轮未擅自联网装包）。
- **真机 4B 模型 / ONNX 向量路**：离线 CI 仅验证工程壳、调度逻辑、RAG 词法/BM25/门控与自检；端到端 `evals/eval_runner.py` 需本地启动 OpenAI 兼容模型服务，P4 向量路需安装可选依赖并放置 `bge-small-zh-v1.5` ONNX 权重。
- **远端合入**：本轮改动仅在本地 `feat/enterprise-restructure` 分支提交，未推送远端、未合入 `main`。

## 下次开工第一步（唯一）
新开干净窗口使用 `software-arch-audit` 对 `feat/enterprise-restructure` 做一次合并前红队审计，确认无误后推送并提 PR 合入 `main`（并同步调整 GitHub 首页置顶仓库）。
