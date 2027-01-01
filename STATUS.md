# STATUS.md — Spark-Harness 项目状态卡

- **当前档位**：`L3 企业级 / 简历标杆`（分支：`main`，已合入 `feat/enterprise-restructure` 与合并前红队审计修复）
- **最近更新**：2027-01-01
- **离线基线**：`pytest` **617 passed, 1 skipped, 0 failed** · `ruff` **0 errors** · `verify_arch.py` **ERROR=0** · RAG 50 题 BM25 **Recall@5=0.94 / MRR=0.834**（no-RAG=`0.0`）

## 刚完成
- 完成合并前 `software-arch-audit` 红队审计并修复 2 项 P0 + 4 项 P1 及顺手边界问题：
  - `RagStore` 加 `check_same_thread=False` + 自动建目录，`RetrievalService` 加 `RLock`，修复工具线程池第 2 次检索崩溃；
  - `main.py` 启动钩子幂等调用 `auth_store.sync_invite_codes()`，修复新库/Docker 冷启动无法注册；
  - `automations.delete_automation` 仅在 `cur.rowcount > 0` 时级联清理 `automation_runs`，并改为短连接避免推理期间持锁与连接泄漏；
  - `RunEventBuffer` 与 `/agent/stream` 续传绑定并校验 `owner`，堵住跨用户重放 IDOR；
  - `GET /auth/invites` 收口为仅管理员（`user.id == 1`）可查；
  - `DELETE /skills/{skill_id}` 归位 `return {"ok": True}` 并清理 `GET /connectors` 死代码；
  - 3 处文件上传改为有界读取并超限返回 `413`（`files_upload` 补 `resolve()` 越界复检）；`unhandled_error` 补齐 `request_id`；`req.dict` 改为 `model_dump`；`embedder.py` 锚定 `PROJECT_DIR`；`errors.py` 去除个人盘符路径；`connectors/shell/connector.py` 接入 `SHELL_WORK_DIR`；补齐 `docs/MAP.md` 路由表与 `tests/test_redteam_audit_fixes.py`（8 项回归全绿）。
- 从 `origin/sjl-dev` 切出重构分支，清理 `artifacts/`、`docs/obsidian/.obsidian/`、`notes/_latency_benchmark/`、3 份书稿草稿与根目录过程杂物。
- 移除 Git 追踪的 `.env`，补齐 `.env.example`、`.gitattributes`（LF）、`.gitignore` 与 `.cursorignore`。
- 完成零断链分层归位（`src/`、`tests/`、`evals/`、`evals/research/`、`tools/`、`docs/assets/`），补齐 `pyproject.toml`、`LICENSE`、`Dockerfile`、`docker-compose.yml`、`.github/workflows/ci.yml` 与棘轮门禁。

## 当前未覆盖 / 待确认
- **前端构建**：待本地安装 `web/node_modules` 后核验 `npm run build`（本轮未擅自联网装包）。
- **真机 4B 模型 / ONNX 向量路**：离线 CI 仅验证工程壳、调度逻辑、RAG 词法/BM25/门控与自检；端到端 `evals/eval_runner.py` 需本地启动 OpenAI 兼容模型服务，P4 向量路需安装可选依赖并放置 `bge-small-zh-v1.5` ONNX 权重。
- **远端合入**：本轮修复已完成回归并将 `feat/enterprise-restructure` 推送及快进合入 `main`。

## 下次开工第一步（唯一）
按 `docs/INBOX.md` 逐步推进前端 CI 构建核验与剩余 P2 债（`worker_supervisor` 单卡唯一闸门统一、`reflexion.py` 按 `owner` 隔离）。
