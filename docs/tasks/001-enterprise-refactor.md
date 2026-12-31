# 任务卡 001：Spark-Harness 企业级重构与工程门禁封装

- **分支**：`feat/enterprise-restructure`（基线 `origin/sjl-dev`）
- **状态**：已完成

## 目标
把平铺 208 项的 `sjl-dev` 完整工程整理为可直接展示给面试官与评委的企业级开源标杆仓：干净目录、零密钥、可安装、可容器化、0 元离线 CI 门禁全绿、活体文档齐全。

## 明确不做
- 不改动业务逻辑阈值、不删除有效测试断言、不重写 Web 前端、不强推远端。

## 变更范围
- 清理：`artifacts/`、`docs/obsidian/.obsidian/`、`notes/_latency_benchmark/`、3 份书稿草稿、过程文档、旧 bat、`.env`。
- 归位：`src/`、`tests/`、`evals/`、`evals/research/`、`tools/`、`docs/design/`、`docs/assets/`。
- 加固：`src/config.py`（环境变量优先 + `PROJECT_DIR` + 移除硬编码盘符）、`src/main.py`（`X-Request-ID`）、`tests/test_loop.py`（隔离真机联调）、`.gitattributes`（锁定 LF）、新增 `tests/test_enterprise_hardening.py`。
- 封装：`pyproject.toml`、`LICENSE`、`Dockerfile`、`docker-compose.yml`、`.github/workflows/ci.yml`、`tools/verify_arch.py` + `tools/arch-baseline.json`、`AGENTS.md`、`STATUS.md`、`docs/*`、`README.md`。

## 验收结果（2026-12-31 实测）
- `ruff check src tests evals`：`All checks passed!`（0 errors）
- `python tools/verify_arch.py`：`ERROR=0`（退出码 0，77 个存量超标文件锁入棘轮基线）
- `RAG_VECTOR=off python -B -m pytest -q`：`609 passed, 1 skipped, 6 warnings in 124.33s`（跳过项为 `test_loop.py::test_integration` 真机联调，需 `SPARK_RUN_LIVE_TESTS=1`）
- `evals/eval_runner.py --self-test`：退出码 0（判卷自检通过，含反例拦截）
- `evals/eval_rag_retrieval.py --self-test`：退出码 0（指标自检通过）
- `evals/eval_rag_retrieval.py`（50 题开发集，纯词法 BM25）：Recall@5=`0.94`，多 gold 全中率=`0.92`，MRR=`0.834`，no-RAG 字面=`0.0`（绝对增益 `+0.94`）；短语路 `0.72/0.6408`，RRF 混合 `0.84/0.778`（负面结论守卫生效）
