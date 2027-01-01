"""P4 向量编码器：bge-small-zh-v1.5（ONNX Runtime，CPU）。

设计约束（按优先级）：
1. **可选依赖，优雅降级**：onnxruntime/tokenizers 缺失、模型目录不存在、加载任何一步失败
   —— 都不许抛到业务层。`available()` 返回 False 时 service 退回纯词法路，
   现有行为一字不变。向量是增强，不是地基。
2. **引擎层不绑 numpy**：编码输出一律 list[float]（长度 512，L2 归一），
   点积在 retriever 里用纯 Python 算——330 块规模完全够。
3. bge 官方口径：passage 直接 CLS pooling + 归一；query 带检索指令前缀
   "为这个句子生成表示以用于检索相关文章："。

质量背书（2026-10-13 预评测，dev 50 题）：
    lexical 0.94/0.834 · vector 0.92/0.838 · hybrid(RRF 0.7/0.3) 0.96/0.903
"""

from __future__ import annotations

import threading

import config

_LOCK = threading.Lock()
_ENGINE = None          # None=未初始化；False=不可用（不再重试刷屏）；对象=可用
_TOKENIZER = None

QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
_DIM = 512


def _try_load():
    global _ENGINE, _TOKENIZER
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer
        from pathlib import Path

        root = Path(config.RAG_EMBED_MODEL_DIR)
        if not root.is_absolute():
            root = config.PROJECT_DIR / root
        model = root / "onnx" / "model.onnx"
        tok = root / "tokenizer.json"
        if not model.is_file() or not tok.is_file():
            _ENGINE = False
            return False
        sess = ort.InferenceSession(
            str(model), providers=["CPUExecutionProvider"],
            sess_options=_session_options(ort),
        )
        tokenizer = Tokenizer.from_file(str(tok))
        tokenizer.enable_truncation(config.RAG_EMBED_MAX_TOKENS)
        _TOKENIZER = tokenizer
        _ENGINE = sess
        return True
    except Exception:
        _ENGINE = False
        return False


def _session_options(ort):
    so = ort.SessionOptions()
    so.inter_op_num_threads = 1
    so.intra_op_num_threads = 2   # 让位给 4B 推理，embed 慢一点无所谓
    return so


def available() -> bool:
    """向量路是否可用（首次调用尝试加载，失败则本进程不再重试）。"""
    if _ENGINE is None:
        with _LOCK:
            if _ENGINE is None:
                _try_load()
    return bool(_ENGINE)


def encode(texts: list[str], *, is_query: bool = False) -> list[list[float]]:
    """批量编码为归一化向量。不可用时抛 RuntimeError——调用方应先用 available() 判。

    一次前向 16 条（padding 到批内最长）：逐条推的全库 embed 要 25s，
    批量后 ~3s——sync 与测试套件的时长都卡在这一点上。
    """
    if not available():
        raise RuntimeError("向量编码器不可用")
    import numpy as np

    if is_query:
        texts = [QUERY_PREFIX + t for t in texts]
    out_vecs: list[list[float]] = []
    B = 16
    for i in range(0, len(texts), B):
        # 必须小写：Xenova 的 tokenizer.json 没烘进 do_lower_case，HF/ST 是在外面补的；
        # 不转小写 "Spark-X2.5" 类词分片与训练不一致，实测 dev Recall@5 掉 0.08。
        batch = [t.lower() for t in texts[i:i + B]]
        encs = _TOKENIZER.encode_batch(batch)
        maxlen = max(len(e.ids) for e in encs)
        ids = np.zeros((len(encs), maxlen), dtype=np.int64)
        mask = np.zeros((len(encs), maxlen), dtype=np.int64)
        for j, e in enumerate(encs):
            ids[j, :len(e.ids)] = e.ids
            mask[j, :len(e.attention_mask)] = e.attention_mask
        feeds = {"input_ids": ids,
                 "attention_mask": mask,
                 "token_type_ids": np.zeros_like(ids)}
        out = _ENGINE.run(None, feeds)[0]        # (b, seq, 512)
        cls = out[:, 0, :]                        # bge: CLS pooling
        norms = np.linalg.norm(cls, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        out_vecs.extend(((cls / norms).astype("float32")).tolist())
    return out_vecs


def encode_one(text: str, *, is_query: bool = False) -> list[float]:
    return encode([text], is_query=is_query)[0]
