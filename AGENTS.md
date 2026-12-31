# AGENTS.md（Spark-Harness 工程护栏）

> 导航索引：进度 → `STATUS.md`｜需求/红线 → `docs/product/spec.md`｜架构图与面试 4 主链导读 → `docs/architecture.md`｜模块连线 → `docs/MAP.md`｜运维排错 → `docs/RUNBOOK.md`｜评测说明 → `evals/README.md`。

## 1. 四条日常硬规矩
1. **目录分工与零平铺堆积**：
   - `src/`：运行时核心源码（模型连接、循环控制、工具与审批、断点恢复、混合 RAG、记忆、HTTP 服务）；
   - `tests/`：离线 `pytest` 自动化测试（零模型、零网络，真机联调必须加 `SPARK_RUN_LIVE_TESTS=1` 守卫）；
   - `evals/`：核心评测脚本与冻结数据集；`evals/research/`：LoCoMo / 中文时序等专项研究实验；
   - `tools/`：工程门禁脚本（`verify_arch.py` / `arch_boundaries.py`）与手工真机脚本（`tools/manual_checks/`）。
2. **改连线必改 `docs/MAP.md`**：凡增删或修改 API 路由、SQLite 表、核心模块接口或评测入口，必须同步更新 `docs/MAP.md`（保持 ≤ 100 行）。
3. **灵感分流不混装**：开发途中冒出的无关想法或二期优化，只追加一行到 `docs/INBOX.md`，不混进当前提交。
4. **三区隔离与根目录洁癖**：
   - 现役真相区：`src/`、`tests/`、`evals/`、`connectors/`、`experts/`、`examples/`、`notes/`、`web/`、`docs/MAP.md`、`docs/architecture.md`、`docs/RUNBOOK.md`、`STATUS.md`；
   - 冷归档区：`docs/design/`、`docs/archive/`（历史设计与复盘笔记，AI 默认禁读禁仿）；
   - 临时沙箱区：`.sandbox/`（已 gitignore，调试截图、日志、临时脚本全放这里，禁丢根目录）。

## 2. 安全、质量与棘轮底线
- **棘轮基线只减不增**：`tools/arch-baseline.json` 锁定存量超标文件行数与指标，新增文件必须遵守普通模块 ≤ 250 行、零空 `except: pass` / 空 `catch {}`、零 TS `: any` / `@ts-ignore`。
- **零密钥入库**：只提交 `.env.example`，禁止提交 `.env`、`data/*.db`、`models/` 或真实 API Key；`config.py` 读取优先级固定为 `系统环境变量 > .env > 默认值`。
- **测试隔离红线**：自动化测试禁止改写 `notes/` 真实演示笔记；任何写入必须走 `tmp_path` 或退出清理。
- **禁自造分身**：更新原地覆写原文件，严禁留 `_v2` / `_new` / `_final` / `_bak` / `(1)`。

## 3. 提交与验收节奏
- 提交前必跑：
  1. `ruff check src tests evals`
  2. `python tools/verify_arch.py`
  3. `python -B -m pytest -q`
  4. `PYTHONPATH=src:evals python evals/eval_runner.py --self-test`（Windows PowerShell 用 `$env:PYTHONPATH='src;evals'`）
- 一提交一主题，格式：`feat:` / `fix:` / `refactor:` / `docs:` / `chore:` + 一句中文；禁 `git add -A`。
