"""SSE 断线续传端到端测试（Wave 5 子项5）。

用真账号体系 + TestClient + 假 agent_loop.run，验证三条硬要求：
  1. 每个 SSE 帧带 run_id + seq（前端可记断点）；
  2. 带 stream_run_id + last_seq 重连 → 只补发 seq > last_seq 的事件；
  3. **续传不会重新执行任务**（假 run 的调用次数必须仍是 1）。
另测：缓冲不存在时返回 410 而不是静默重跑。
"""

import json
import time

import agent_loop
import run_event_buffer


def _register():
    import auth_store
    code = f"RESUME-TEST-{time.time_ns() % 10 ** 8}"
    auth_store.create_invite(code, max_uses=1, note="SSE 续传测试")
    uname = f"rs_{time.time_ns() % 10 ** 7}"
    token = auth_store.register(uname, "pass123456", code)["token"]
    return uname, {"Authorization": f"Bearer {token}"}


def _frames(resp):
    return [
        json.loads(line[len("data: "):])
        for line in resp.text.split("\n\n")
        if line.startswith("data: ")
    ]


def test_stream_frames_carry_run_id_and_seq():
    from fastapi.testclient import TestClient
    import main

    _uname, headers = _register()
    calls = {"n": 0}

    def fake_run(text, history=None, resume_answer=None, verbose=True,
                 emit=None, skill=None, **kwargs):
        calls["n"] += 1
        if emit:
            emit({"type": "delta", "text": "你"})
            emit({"type": "delta", "text": "好"})
        return {
            "answer": "你好", "rounds": 1, "stopped_by": "done",
            "tool_trace": [], "tokens": 5, "seconds": 0.2,
            "trace_id": "t-resume", "mode": "direct", "plan": [],
            "reflections": [], "replans": 0, "complexity": 0,
            "actions": [], "ask": None,
        }

    origin_run = agent_loop.run
    agent_loop.run = fake_run
    try:
        client = TestClient(main.app, raise_server_exceptions=False)
        resp = client.post("/agent/stream", json={"text": "你好"}, headers=headers)
    finally:
        agent_loop.run = origin_run

    assert resp.status_code == 200
    frames = _frames(resp)
    # 每帧都必须带 run_id 与 seq
    assert all(f.get("run_id") for f in frames), [f for f in frames if not f.get("run_id")]
    assert all("seq" in f for f in frames)
    # seq 严格递增
    seqs = [f["seq"] for f in frames]
    assert seqs == sorted(seqs)
    assert len(set(seqs)) == len(seqs)


def test_resume_replays_only_gap_and_does_not_reexecute():
    from fastapi.testclient import TestClient
    import main

    _uname, headers = _register()
    calls = {"n": 0}

    def fake_run(text, history=None, resume_answer=None, verbose=True,
                 emit=None, skill=None, **kwargs):
        calls["n"] += 1
        if emit:
            emit({"type": "delta", "text": "一"})
            emit({"type": "delta", "text": "二"})
            emit({"type": "delta", "text": "三"})
        return {
            "answer": "一二三", "rounds": 1, "stopped_by": "done",
            "tool_trace": [], "tokens": 5, "seconds": 0.2,
            "trace_id": "t-resume2", "mode": "direct", "plan": [],
            "reflections": [], "replans": 0, "complexity": 0,
            "actions": [], "ask": None,
        }

    origin_run = agent_loop.run
    agent_loop.run = fake_run
    try:
        client = TestClient(main.app, raise_server_exceptions=False)
        # 第一次连接：正常跑完
        first = client.post("/agent/stream", json={"text": "你好"}, headers=headers)
        assert first.status_code == 200
        first_frames = _frames(first)
        run_id = first_frames[0]["run_id"]
        assert calls["n"] == 1, "第一次请求应执行一次"
        assert first_frames[-1]["type"] == "done"

        # 模拟"断线"：只收到了前 2 帧就断开，现在带 last_seq=2 重连
        last_seq = first_frames[1]["seq"]
        resumed = client.post(
            "/agent/stream",
            json={
                "text": "你好",
                "stream_run_id": run_id,
                "last_seq": last_seq,
            },
            headers=headers,
        )
    finally:
        agent_loop.run = origin_run

    assert resumed.status_code == 200
    resumed_frames = _frames(resumed)
    # 只补发 seq > last_seq 的事件
    assert all(f["seq"] > last_seq for f in resumed_frames), [f["seq"] for f in resumed_frames]
    # 关键：任务没有被重新执行
    assert calls["n"] == 1, f"续传不应重新执行任务，却跑了 {calls['n']} 次"
    # 补发的最后一帧仍是 done，且带完整结果（补齐断线时没收到的答案）
    assert resumed_frames[-1]["type"] == "done"
    assert resumed_frames[-1].get("answer") == "一二三"
    # done 只出现一次（缓冲里已有的 done 会被补发，不再重复追加）
    assert [f["type"] for f in resumed_frames].count("done") == 1


def test_resume_after_full_completion_replays_from_scratch():
    """已经全部收到的运行（last_seq=0）重连时回放全序列，done 仍只出现一次。"""
    from fastapi.testclient import TestClient
    import main

    _uname, headers = _register()
    calls = {"n": 0}

    def fake_run(text, history=None, resume_answer=None, verbose=True,
                 emit=None, skill=None, **kwargs):
        calls["n"] += 1
        if emit:
            emit({"type": "delta", "text": "甲"})
        return {
            "answer": "甲", "rounds": 1, "stopped_by": "done",
            "tool_trace": [], "tokens": 1, "seconds": 0.1,
            "trace_id": "t-r3", "mode": "direct", "plan": [],
            "reflections": [], "replans": 0, "complexity": 0,
            "actions": [], "ask": None,
        }

    origin_run = agent_loop.run
    agent_loop.run = fake_run
    try:
        client = TestClient(main.app, raise_server_exceptions=False)
        first = client.post("/agent/stream", json={"text": "你好"}, headers=headers)
        first_frames = _frames(first)
        run_id = first_frames[0]["run_id"]
        again = client.post(
            "/agent/stream",
            json={"text": "你好", "stream_run_id": run_id, "last_seq": 0},
            headers=headers,
        )
    finally:
        agent_loop.run = origin_run

    assert again.status_code == 200
    again_frames = _frames(again)
    assert calls["n"] == 1
    # 从头回放，条数应与首次一致
    assert len(again_frames) == len(first_frames)
    assert [f["type"] for f in again_frames].count("done") == 1


def test_resume_with_unknown_run_id_returns_410_not_reexecute():
    """缓冲不存在时必须明确拒绝（410），绝不静默重跑任务。"""
    from fastapi.testclient import TestClient
    import main

    _uname, headers = _register()
    calls = {"n": 0}

    def fake_run(text, history=None, resume_answer=None, verbose=True,
                 emit=None, skill=None, **kwargs):
        calls["n"] += 1
        return {
            "answer": "x", "rounds": 1, "stopped_by": "done",
            "tool_trace": [], "tokens": 1, "seconds": 0.1,
            "trace_id": "t-x", "mode": "direct", "plan": [],
            "reflections": [], "replans": 0, "complexity": 0,
            "actions": [], "ask": None,
        }

    origin_run = agent_loop.run
    agent_loop.run = fake_run
    try:
        client = TestClient(main.app, raise_server_exceptions=False)
        resp = client.post(
            "/agent/stream",
            json={"text": "你好", "stream_run_id": "r-does-not-exist", "last_seq": 3},
            headers=headers,
        )
    finally:
        agent_loop.run = origin_run

    assert resp.status_code == 410
    assert calls["n"] == 0, "续传失败时绝不能偷偷重跑任务"
