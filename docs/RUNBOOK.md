# RUNBOOK.md — 启动、部署与 30 秒排错手册

## 1. 零模型离线验证（无需 GPU、无需 API Key）

```bash
# 安装运行与开发依赖
pip install -e ".[dev]"

# Windows PowerShell
$env:RAG_VECTOR = "off"
$env:PYTHONPATH = "src;evals;evals/research"
ruff check src tests evals
python tools/verify_arch.py
python -B -m pytest -q
python evals/eval_runner.py --self-test
python evals/eval_rag_retrieval.py --self-test
python evals/eval_rag_retrieval.py

# macOS / Linux
RAG_VECTOR=off PYTHONPATH=src:evals:evals/research pytest -q
```

## 2. 本地启动服务

```bash
cp .env.example .env
# 按需修改 .env 中的 MODEL_URL（指向本地 llama.cpp / Ollama / vLLM 的 /v1 地址）
PYTHONPATH=src uvicorn main:app --host 127.0.0.1 --port 8000
```

可选前端开发模式（另开终端）：
```bash
cd web
npm install
npm run dev
```

## 3. Docker 启动

```bash
cp .env.example .env
docker compose up --build -d
curl -i http://127.0.0.1:8000/health
```

## 4. 30 秒常见故障排错表

| 现象 | 优先排查 | 一句话修复 |
| :--- | :--- | :--- |
| 启动提示 `ModuleNotFoundError: main` / `config` | 是否设置 `PYTHONPATH` 或使用 `pip install -e .` | 设置 `PYTHONPATH=src:evals:evals/research`（Windows 用 `;`） |
| `/ask` 或 `/agent` 返回 `503` | 本地推理服务是否已启动、`MODEL_URL` 端口是否一致 | 检查 `curl $MODEL_URL/models` 或在 `.env` 更新 `MODEL_URL` |
| 返回 `429` | 本地单卡排队闸门已满或上游卡慢 | 查 `GET /traces/stats` 确认耗时；按需调大 `QUEUE_WAIT_SECONDS` |
| 冻结数据集报 SHA-256 不一致 | Windows Git 是否把 JSON 转成了 CRLF | 仓库已含 `.gitattributes` 锁定 LF；重拉 `git checkout -- data/` |
| 缺 ONNX 模型导致 RAG 初始化变慢 | 是否安装了可选向量包但未放权重 | 设 `RAG_VECTOR=off` 走纯词法，或按 `.env.example` 配置 `RAG_EMBED_MODEL_DIR` |
| 测试结束 `notes/` 多出 `_自测*` | 某次手动强杀了测试进程 | 清理 `notes/_自测*`（已加入 `.gitignore` 与索引排除规则） |
