"""读配置。

职责只有一件事：把 .env 里的值取出来，缺项就给默认值。
不写死任何值在业务代码里 —— 这样换模型、改端口只改 .env。
"""

import os
from pathlib import Path

# 项目根目录：支持环境变量覆盖，避免 src/ 布局下相对路径漂移
PROJECT_DIR = Path(
    os.environ.get("SPARK_PROJECT_DIR") or Path(__file__).resolve().parent.parent
).resolve()

# ---------- 第一步：把 .env 读成字典 ----------


def _load_env_file():
    env_path = Path(os.environ.get("SPARK_ENV_FILE") or (PROJECT_DIR / ".env"))
    data = {}
    if not env_path.exists():
        return data
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        # 跳过空行和以 # 开头的注释行
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip()
    return data


_env = _load_env_file()


def _get(key, default):
    """取值优先级：系统环境变量 > .env 文件 > 代码默认值。"""
    if key in os.environ and os.environ[key] != "":
        return os.environ[key]
    return _env.get(key, default)


# ---------- 第二步：把值变成程序的配置项 ----------

MODEL_URL = _get("MODEL_URL", "http://127.0.0.1:8080/v1")
MODEL_NAME = _get("MODEL_NAME", "spark-x2.5-4b")
TIMEOUT = int(_get("TIMEOUT", "60"))
TEMPERATURE = float(_get("TEMPERATURE", "1.0"))
TOP_P = float(_get("TOP_P", "0.95"))
MAX_TOKENS = int(_get("MAX_TOKENS", "1024"))
ENABLE_THINKING = _get("ENABLE_THINKING", "false").strip().lower() == "true"

# 组件③ 循环控制器用：跑哪种循环 + plan 模式的三个闸门
LOOP_MODE = _get("LOOP_MODE", "auto").strip().lower()      # auto / react / plan
MAX_STEPS = int(_get("MAX_STEPS", "5"))                    # 一次计划最多几步
MAX_REPLANS = int(_get("MAX_REPLANS", "2"))                # 最多重新规划几次
STEP_ROUNDS = int(_get("STEP_ROUNDS", "3"))                # 单步内最多几轮工具
REFLEXION_ON = _get("REFLEXION_ON", "true").strip().lower() == "true"
# 计划模式下，每一步执行时看不看得见前面几步的结果：
#   isolated = 严格隔离（最省 token，但"对比 A 和 B"这类任务会吃力）
#   carry    = 带上前面步骤的精简结果（对比类更稳，token 略高）
STEP_CONTEXT = _get("STEP_CONTEXT", "carry").strip().lower()

# 工具说明书精简模式（Phase 104）：描述取首句、参数只留类型。
# 默认开——A/B 实测（spec-v1，工具类目 60 条×2 臂）：工具正确率两臂均为 0 错误，
# token 总量 381,615 → 289,726（-24%），预算收口 20→11；说明书 3710 → 2281 字符。
# 要回全量说明书（含参数级详细说明）就在 .env 设 TOOL_SPEC_SLIM=false。
TOOL_SPEC_SLIM = _get("TOOL_SPEC_SLIM", "true").strip().lower() == "true"
CARRY_CHARS = int(_get("CARRY_CHARS", "300"))

# 组件② 工具层用：笔记根目录（相对本项目目录；工具只能在这个目录内活动）
NOTES_ROOT = _get("NOTES_ROOT", "notes")

# 组件② RAG 检索层用：知识库索引根（默认复用笔记根）与索引库文件位置。
RAG_ROOT = _get("RAG_ROOT", NOTES_ROOT)
RAG_DB_PATH = _get("RAG_DB_PATH", "data/rag.db")

# RAG 打分器：bm25（默认，真实 TF + IDF + 长度归一）/ legacy（Wave 5-6 覆盖率公式）。
# 出问题时把 .env 的 RAG_SCORER 改成 legacy 即回到改造前的行为，不用回滚代码。
RAG_SCORER = _get("RAG_SCORER", "bm25").strip().lower()

# RAG 索引刷新：进程内首次检索必同步一次，之后距上次同步超过这个秒数才再同步。
# 旧判据是"库里没文档才同步"，结果索引建好就永不刷新，把后来加的排除规则架空了。
RAG_SYNC_TTL_SECONDS = int(_get("RAG_SYNC_TTL_SECONDS", "300"))

# RAG 拒答门：top1 的**置信度**（该块覆盖了 query 多少 IDF 质量，0~1）低于它就
# 当作"库里没有"，让工具回拒答文案而不是让模型硬编。
# 用置信度而不是分数：BM25 分数随语料规模漂移，绝对阈值会把小笔记库的正确答案全拒掉
# （实测 2 块库里正确命中 top1 仅 4.08，279 块库里同判据是 30+）。
# 标定入口：`python eval_rag_retrieval.py --gate`（正例=开发集，负例=rag_eval_negatives）。
# 置 0.0 = 关闭门控（回到"只要有命中就往 prompt 里塞"的旧行为）。
#
# 0.062 是 2026-10-12 标定值（bm25 打分，29 篇语料，`python eval_rag_retrieval.py --gate`）：
#   正例 50 条 top1 置信度  min 0.037 / p25 0.167 / 中位 0.247
#   负例 22 条             off_domain max 0.155；near_miss 中位 0.128、max 0.198
#   预算取"可答正例(检索 top5 内有 gold)被误拒 ≤5%" → 0.062，
#   此时拒答 31.8% 的负例、误拒可答正例 4.3%。
# 想更激进地挡幻觉可以往上抬，代价按这条曲线走：0.09 → 拒答 40.9% / 误拒 10.6%。
RAG_GATE = float(_get("RAG_GATE", "0.062"))

# P3 Query 改写开关：对话腔长句先让主模型归一成 2~6 个关键词，原句+改写句双路检索
# RRF 并集（见 rag/service.py build_context 的 rewrite 参数）。
# 实测（6 条对话腔离线 A/B）：单原句 Recall@5 0.5 → 双路 0.667、MRR 0.389→0.471。
# 代价：≥18 字的 query 每次多 1 次本地模型调用（~1-3s，零 Credits）；关掉退回纯原句。
RAG_QUERY_REWRITE = _get("RAG_QUERY_REWRITE", "1").strip().lower() not in ("0", "false", "off", "")

# ---------- P4 向量路（bge-small-zh-v1.5，ONNX/CPU）----------
# 三态开关：auto=有 onnxruntime+模型就开、缺了自动退词法（推荐默认）；on/off=强制。
# 预评测（2026-10-13 dev50）：lexical 0.94 · vector 0.92 · hybrid 0.96/MRR 0.903。
# 唯一看进程环境变量的键：测试套件用 RAG_VECTOR=off 跑纯词法快路径（全量嵌入
# 让每个建临时索引的测试多背 ~50s，整套 176s→1280s）；默认（不设变量）行为不变。
# 只对这个键开此例外，不动 _get 的全局语义，避免环境变量意外覆盖 .env 的其他项。
RAG_VECTOR = _get("RAG_VECTOR", "auto").strip().lower()
# 模型目录（95MB ONNX，不进仓库；下载位置见 rag/embedder.py 文档）
RAG_EMBED_MODEL_DIR = _get("RAG_EMBED_MODEL_DIR", "models/bge-small-zh-v1.5")
RAG_EMBED_MAX_TOKENS = int(_get("RAG_EMBED_MAX_TOKENS", "512"))
# 向量路独立放行判据（与词法门并列，任一满足即过门）：top1 cosine ≥ RAG_VECTOR_GATE
# **且** top1-top2 margin ≥ RAG_VECTOR_MARGIN。2026-10-13 标定：窄域里负例 cos 也能到
# 0.41~0.60（单看 cos≥0.45 会放 32% 负例进水），但负例 margin 全 ≤0.043、
# 可答正例 margin p90=0.142 —— 组合判据下负例漏过 0/22、可答正例额外放行 30%
# （与词法门的放行集互补）。口径写死在 rag/vectors.py strong_hit。
RAG_VECTOR_GATE = float(_get("RAG_VECTOR_GATE", "0.50"))
RAG_VECTOR_MARGIN = float(_get("RAG_VECTOR_MARGIN", "0.05"))
# 融合权重：dev 扫描定案（w=0.7 时 R5 0.96、零打坏；0.5 会打坏"计划里没做完的"）
RAG_FUSION_LEX_W = float(_get("RAG_FUSION_LEX_W", "0.7"))
# **自适应融合**：词法 top1 置信度 ≥ 此值时向量路完全退场（不融、不占位）。
# 留出集一次性确认教训（2026-10-13）：全量融合下 holdout Recall@5 0.611→0.556——
# 词法能精准命中的题被向量块挤掉 gold。改成"词法弱才让向量补位"后：
# dev 融合门槛 0.2 时语境 MRR 0.84→0.89、Recall 不降，且结构上杜绝该类回退。
# 阈值取 dev（0.15/0.2/0.3 同带，取偏保守的 0.2），留出只用于最终确认。
RAG_VECTOR_FUSE_BELOW = float(_get("RAG_VECTOR_FUSE_BELOW", "0.2"))

# 访问根：手机端可浏览/读/下载/上传的范围，支持配置多个（英文逗号分隔）。
# 例：ACCESS_ROOT=C:/,D:/,E:/  或  ACCESS_ROOT=~/work,E:/
# 支持绝对路径或 home 简写（如 ~/）。留空 = 不启用全盘访问，访问根退回笔记根，行为与旧版一致。
ACCESS_ROOTS = [
    Path(part.strip()).expanduser().resolve()
    for part in _get("ACCESS_ROOT", "").split(",")
    if part.strip()
]

# 组件② 技能包用：已安装技能放哪（相对本项目目录）。
# 一个技能 = 一个子目录，里面一份 SKILL.md；内置技能仍写在 tools.py 里，不占这里。
SKILLS_ROOT = _get("SKILLS_ROOT", "skills")

# 专家层（专家 = 人设 + 启用的技能集 + 模型档位 + 轮次预算；Phase 1 最小实现）。
# 不传 expert 时用的默认专家；缺省回退现有单一人设「笔记管家」。
EXPERTS_ROOT = _get("EXPERTS_ROOT", "experts")
DEFAULT_EXPERT = _get("DEFAULT_EXPERT", "notes-butler")

# 组件⑧ 连接器用：外部能力源放哪（相对本项目目录）。
# 只有 CONNECTORS_ROOT/<id>/connector.py 且 <id> 在 ENABLED_CONNECTORS 才加载。
# 空 ENABLED_CONNECTORS = 不加载任何连接器（安全默认）。
CONNECTORS_ROOT = _get("CONNECTORS_ROOT", "connectors")
ENABLED_CONNECTORS = _get("ENABLED_CONNECTORS", "")
# shell 连接器的默认工作根（相对项目目录，留空=项目根）；命令 cwd 不得越出此范围。
SHELL_WORK_DIR = _get("SHELL_WORK_DIR", "")

# 组件④ 会话状态用：SQLite 库文件位置 + 回放历史时取最近几轮
DB_PATH = _get("DB_PATH", "data/assistant.db")
HISTORY_TURNS = int(_get("HISTORY_TURNS", "6"))
# 模型上下文里回放最近几轮对话（组件③用）：原文保留，更早的丢
HISTORY_REPLAY_ROUNDS = int(_get("HISTORY_REPLAY_ROUNDS", "3"))
HISTORY_REPLAY_CHARS = int(_get("HISTORY_REPLAY_CHARS", "1600"))
# 用真实模型改写滚动摘要的正文（Phase 98）：关=确定性摘要（默认，行为与旧版一致）。
# 开=模型只重写摘要正文，版本/游标簿记与质量门照旧；模型失败自动回退确定性摘要。
SUMMARY_MODEL_ON = _get("SUMMARY_MODEL_ON", "false").strip().lower() == "true"

# 组件⑤ 兜底与限流用：单次请求总时长 / token 预算 / 排队等待上限
MAX_SECONDS = int(_get("MAX_SECONDS", "90"))
MAX_TOKENS_BUDGET = int(_get("MAX_TOKENS_BUDGET", "12000"))
PROMPT_CONTEXT_TOKENS = int(_get("PROMPT_CONTEXT_TOKENS", "6000"))
OUTPUT_TOKEN_RESERVE = int(_get("OUTPUT_TOKEN_RESERVE", str(MAX_TOKENS)))
# legacy 保持现有预算；显式设为 3k/4k/6k 时启用安全余量策略档位。
CONTEXT_POLICY_PROFILE = _get("CONTEXT_POLICY_PROFILE", "legacy").strip().lower()
CONTEXT_SAFETY_MARGIN = int(_get("CONTEXT_SAFETY_MARGIN", "0"))
TOKENIZER_BACKEND = _get("TOKENIZER_BACKEND", "heuristic").strip().lower()
TOKENIZER_MODEL = _get("TOKENIZER_MODEL", MODEL_NAME)
TOOL_RESULT_TOKEN_BUDGET = int(_get("TOOL_RESULT_TOKEN_BUDGET", "900"))
TOOL_RUNTIME_POLICY = _get("TOOL_RUNTIME_POLICY", "legacy").strip().lower()
TOOL_RETRY_BUDGET = int(_get("TOOL_RETRY_BUDGET", "2"))
QUEUE_WAIT_SECONDS = int(_get("QUEUE_WAIT_SECONDS", "30"))

# Trace 保留：低流量本地模式默认全量采样；异常和慢请求保留更久。
TRACE_RETENTION_DAYS = int(_get("TRACE_RETENTION_DAYS", "30"))
TRACE_ERROR_RETENTION_DAYS = int(_get("TRACE_ERROR_RETENTION_DAYS", "90"))
TRACE_SLOW_RETENTION_DAYS = int(_get("TRACE_SLOW_RETENTION_DAYS", "90"))
TRACE_IMPORTANT_RETENTION_DAYS = int(_get("TRACE_IMPORTANT_RETENTION_DAYS", "180"))
TRACE_SLOW_SECONDS = float(_get("TRACE_SLOW_SECONDS", "30"))

# 组件⑦ 账号与邀请码用
# 账号单独一个库文件：和聊天记录分开，一个坏了不影响另一个
AUTH_DB_PATH = _get("AUTH_DB_PATH", "data/auth.db")
# 首批邀请码，格式 CODE:可用次数:备注，多个用逗号隔开。
# 只在"库里还没有这张码"时播种；之后改这里不会覆盖已用掉的次数
BOOTSTRAP_INVITE_CODES = _get("BOOTSTRAP_INVITE_CODES", "SPARK-2026:5:首批内测")
# 是否强制鉴权。true = /agent /sessions 必须带登录 token；
# 想用 curl 裸调后端调试时改成 false（页面上的门禁不受这个开关影响）
AUTH_REQUIRED = _get("AUTH_REQUIRED", "true").strip().lower() == "true"
# 登录 token 的有效期（天）
TOKEN_DAYS = int(_get("TOKEN_DAYS", "7"))

# 是否开放局域网访问：true = 绑 0.0.0.0，启动时打印本机 IP 和二维码
LAN = _get("LAN", "false").strip().lower() == "true"


def show():
    """打印当前配置，用来验证配置读对了没有。"""
    print("当前配置：")
    print("  模型地址   :", MODEL_URL)
    print("  模型名     :", MODEL_NAME)
    print("  超时(秒)   :", TIMEOUT)
    print("  温度       :", TEMPERATURE)
    print("  top_p      :", TOP_P)
    print("  最大回复长度:", MAX_TOKENS)
    print("  思考模式   :", "开" if ENABLE_THINKING else "关")
    print("  循环模式   :", LOOP_MODE, "| 计划步数上限:", MAX_STEPS,
          "| 重规划上限:", MAX_REPLANS, "| 单步轮数:", STEP_ROUNDS)
    print("  经验记忆   :", "开" if REFLEXION_ON else "关")
    print("  笔记根目录 :", NOTES_ROOT)
    print("  技能目录   :", SKILLS_ROOT)
    print("  会话库文件 :", DB_PATH, "| 回放历史轮数:", HISTORY_TURNS)
    print("  预算(秒/次) :", MAX_SECONDS, "| 预算(tokens/次):", MAX_TOKENS_BUDGET,
          "| 排队上限(秒):", QUEUE_WAIT_SECONDS)
    print("  Trace 保留   :", TRACE_RETENTION_DAYS, "天 | 异常/慢:",
          TRACE_ERROR_RETENTION_DAYS, "/", TRACE_SLOW_RETENTION_DAYS,
          "天 | 慢阈值:", TRACE_SLOW_SECONDS, "秒")
    print("  上下文预算  :", PROMPT_CONTEXT_TOKENS, "| 输出预留:", OUTPUT_TOKEN_RESERVE,
          "| 策略档位:", CONTEXT_POLICY_PROFILE,
          "| 安全余量:", CONTEXT_SAFETY_MARGIN,
          "| 工具结果预算:", TOOL_RESULT_TOKEN_BUDGET)
    print("  账号库文件 :", AUTH_DB_PATH, "| 强制登录:", "开" if AUTH_REQUIRED else "关",
          "| token 天数:", TOKEN_DAYS)
    print("  局域网访问 :", "开" if LAN else "关")
    print("  首批邀请码 :", BOOTSTRAP_INVITE_CODES)


if __name__ == "__main__":
    show()
