"""SSE 断线续传（Wave 5 子项5）的确定性测试。

核心保证：
  1. 事件按 seq 严格递增写入缓冲；
  2. 断线重连（带 last_seq）只补发缺口事件，**不重新执行**；
  3. 运行结束后仍可回放（补齐最后一帧 done）；
  4. 缓冲过期后明确拒绝，不静默重跑。

只测 run_event_buffer 模块本身（不起模型、不起 HTTP 服务），
保证逻辑与线程安全边界正确；端到端 SSE 由 test_stream.py 覆盖。
"""

import time

from run_event_buffer import RunEventBuffer, RunEventBufferRegistry


def _event(seq, type_="delta", text=""):
    return {"type": type_, "sequence": seq, "run_id": "r1", "trace_id": "t1",
            "payload": {"text": text}}


def test_buffer_since_returns_only_after_last_seq():
    buf = RunEventBuffer("r1")
    for i in range(1, 6):
        buf.append(_event(i))
    # 断线前收到 seq<=3，重连只应补 4、5
    replayed = buf.since(3)
    assert [e["sequence"] for e in replayed] == [4, 5]


def test_buffer_since_zero_replays_everything():
    buf = RunEventBuffer("r1")
    for i in range(1, 4):
        buf.append(_event(i))
    assert [e["sequence"] for e in buf.since(0)] == [1, 2, 3]


def test_buffer_last_seq_tracks_highest():
    buf = RunEventBuffer("r1")
    assert buf.last_seq() == 0
    buf.append(_event(1))
    buf.append(_event(2))
    assert buf.last_seq() == 2
    # 重放到最新后，since 应为空（没有新事件）
    assert buf.since(2) == []


def test_finished_buffer_still_replays_and_keeps_outcome():
    """运行结束后事件仍可回放（补齐断线时没收到的 done 帧）。"""
    buf = RunEventBuffer("r1")
    for i in range(1, 4):
        buf.append(_event(i))
    buf.finish({"answer": "最终答案"})
    assert buf.finished is True
    assert [e["sequence"] for e in buf.since(2)] == [3]
    assert buf.outcome()["answer"] == "最终答案"


def test_unfinished_buffer_never_expires():
    """还在跑的任务不能被 TTL 清掉（否则续传会失败）。"""
    buf = RunEventBuffer("r1", ttl_seconds=0.01)
    buf.append(_event(1))
    time.sleep(0.02)
    assert buf.is_expired() is False


def test_finished_buffer_expires_after_ttl():
    buf = RunEventBuffer("r1", ttl_seconds=0.01)
    buf.append(_event(1))
    buf.finish({"answer": "x"})
    time.sleep(0.02)
    assert buf.is_expired() is True


def test_registry_peek_does_not_create():
    """peek 只查不建——用来判断"还能不能续传"。"""
    reg = RunEventBufferRegistry()
    assert reg.peek("不存在") is None
    buf = reg.get_or_create("r1")
    buf.append(_event(1))
    assert reg.peek("r1") is buf


def test_registry_get_or_create_is_idempotent():
    """同一 run_id 重复取必须拿到同一个缓冲（否则续传拿不到事件）。"""
    reg = RunEventBufferRegistry()
    a = reg.get_or_create("r1")
    b = reg.get_or_create("r1")
    assert a is b


def test_registry_evicts_expired_and_peek_returns_none():
    reg = RunEventBufferRegistry(ttl_seconds=0.01)
    buf = reg.get_or_create("r1")
    buf.append(_event(1))
    buf.finish({"answer": "x"})
    time.sleep(0.02)
    # 已过期，peek 会顺手清掉
    assert reg.peek("r1") is None


def test_buffer_caps_memory_under_flood():
    """超量事件时丢最旧的，保证内存有界（防长任务吃满内存）。"""
    from run_event_buffer import MAX_EVENTS_PER_RUN
    buf = RunEventBuffer("r1")
    for i in range(1, MAX_EVENTS_PER_RUN + 50):
        buf.append(_event(i))
    kept = buf.since(0)
    assert len(kept) == MAX_EVENTS_PER_RUN
    # 保留的是尾部（最新）
    assert kept[-1]["sequence"] == MAX_EVENTS_PER_RUN + 49
