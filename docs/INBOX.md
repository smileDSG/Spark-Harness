# INBOX.md — 灵感停机坪

> 规则：开发途中冒出的无关好点子只在这里追加一行，不混进当前提交。

- [ ] **模块化棘轮瘦身**：按领域渐进将 `src/` 下平铺的 45 个 `.py` 归入子包（如 `core/`、`state/`、`api/`），配合 `tools/verify_arch.py --tighten-baseline` 逐步降低超标文件行数（`agent_loop.py`、`main.py`）。
- [ ] **鉴权安全升级**：将前端登录凭证从 `localStorage` 迁移至 `httpOnly` Cookie + CSRF 防护，并补充 token 滑动续期。
- [ ] **前端 CI 接入**：在 `.github/workflows/ci.yml` 增加 Node.js job，跑 `cd web && npm ci && npm run build` 类型与构建检查。
- [ ] **自动化评测矩阵**：将 `evals/eval_rag_retrieval.py --gate` 报告摘要自动生成为 CI artifact，方便每次改动检索参数时直接对照 PR 差异。
- [ ] **连接器/工具按需挂载**：进一步按任务档位动态裁剪 `rag_search` / 写类工具 schema，压低 8K 窗口占用。
- [ ] **测试隔离加固**：排查并确保 `tests/test_editing.py` 的临时文件改走 `tmp_path` 而非直接读写仓库 `notes/` 目录。
