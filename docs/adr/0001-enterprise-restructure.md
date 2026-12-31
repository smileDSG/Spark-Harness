# ADR-0001：基于 `origin/sjl-dev` 进行企业级分层归位与工程门禁封装

- **状态**：已拍板（分支 B）
- **日期**：2026-12-31

## 1. 背景与发现
改造初期克隆默认 `main` 分支后发现仅含早期 3 次提交；核查远端分支后发现 `origin/sjl-dev` 领先 `main` 28 个提交，完整保留了审批门禁、断点/多进程恢复、BGE-small-zh ONNX 自适应混合 RAG、留出集/负例集、引用溯源与 600+ 项测试。但其根目录平铺 208 项（含误入的 `artifacts/`、`.obsidian/` 插件目录、`_latency_benchmark` 临时产物、书稿修订稿与 `.env`）。

## 2. 决策
1. **底座选择**：弃用老 `main` 与残损外部副本，统一以完整健康的 `origin/sjl-dev` 切出 `feat/enterprise-restructure`。
2. **零断链归位策略**：将核心运行时归入 `src/`、离线测试归入 `tests/`、评测与研究脚本分流至 `evals/` 与 `evals/research/`、工具与真机脚本归入 `tools/`；通过 `pyproject.toml` 的 `pythonpath` + 集中化 `config.PROJECT_DIR` 保持内部导入零破坏，避免一次性改写 1500+ 行 import 引入回归。
3. **杂物清理与安全加固**：移除 `artifacts/`、`docs/obsidian/.obsidian/`、`notes/_latency_benchmark/`、书稿草稿与 `.env`（经键名核查无公网 API Key）；补 `.env.example`、`.gitattributes`（LF 防哈希误报）、`X-Request-ID` 中间件与 `RAG_EMBED_MODEL_DIR` 相对默认路径。
4. **棘轮门禁**：引入 `tools/verify_arch.py` + `tools/arch-baseline.json`，锁定存量超标文件行数（只减不增），不强行做大爆炸式拆分。

## 3. 放弃的备选方案
- **回退 `main` 初版重写**：开发成本低但白白丢弃 28 个提交的审批/恢复/混合 RAG/防泄漏评测核心资产，简历与面试含金量大幅下降。
- **一次性把 `src/` 全部改成深层包结构**：改动半径波及 180+ 文件与大量 `monkeypatch` 字符串路径，回归风险过高；改为写入 `docs/INBOX.md` 后续按棘轮渐进推进。

## 4. 影响范围与回滚
- 仅修改本地新分支 `feat/enterprise-restructure`，原始 `origin/main` 与 `origin/sjl-dev` 完整保留，随时可 `git checkout main` 或 `origin/sjl-dev` 回退。
