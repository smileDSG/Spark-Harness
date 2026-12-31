# Evals — 评测与研究实验目录

本目录区分 **核心工程评测** 与 **专项研究实验**：

| 目录 | 定位 | 代表脚本 | 是否需要真实模型 |
| :--- | :--- | :--- | :--- |
| `evals/` | 产品核心回归、RAG 检索/门控/留出评测、上下文与稳定性压测 | `eval_runner.py` · `eval_tasks.py` · `eval_rag_retrieval.py` · `rag_eval_dataset.py` · `rag_eval_holdout.py` · `rag_eval_negatives.py` | `--self-test` 与 RAG 检索/门控评测完全离线；端到端 `eval_runner.py` 需本地 LLM |
| `evals/research/` | 长对话记忆（LoCoMo）与中文时序理解专项实验 | `eval_locomo*.py` · `grade_locomo*.py` · `eval_chinese_temporal.py` · `grade_chinese_temporal.py` | 评分与数据校验离线；生成实验需本地 LLM |

## 常用命令

```bash
# Windows PowerShell（Linux/macOS 改用 PYTHONPATH=src:evals:evals/research）
$env:PYTHONPATH = "src;evals;evals/research"
$env:RAG_VECTOR = "off"

python evals/eval_runner.py --self-test          # 校验 Agent 判卷逻辑自身
python evals/eval_rag_retrieval.py --self-test   # 校验 RAG 指标计算自身
python evals/eval_rag_retrieval.py               # 跑 50 题开发集 Recall@5 / MRR / no-RAG 对照
python evals/eval_rag_retrieval.py --gate        # 标定拒答门（正例 + 22 条负例）
```
