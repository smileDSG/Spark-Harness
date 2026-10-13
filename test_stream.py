"""流式输出（SSE 全流程事件流）的测试。

分三组，全程不需要真的模型服务：
  A 组：model_client 的流式解析（假 SSE 响应：正文增量 / tool_calls 拼装 / 400 退化非流式）
  B 组：agent_loop 的 emit 钩子（假模型跑状态机，验事件序列与向下兼容）
  C 组：/agent/stream 接口（TestClient + 假 run，验 SSE 帧结构）

跑法：
    python test_stream.py
"""

import sys
import json

import agent_loop
import config
import model_client
import tools

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
_results = []


def check(name, got, want):
    ok = got == want
    _results.append((PASS if ok else FAIL, name))
    if ok:
        print(f"  [通过] {name}")
    else:
        print(f"  [失败] {name}\n         期望 {want!r}\n         实际 {got!r}")
        if "pytest" in sys.modules:  # pytest 不看 run_all 的返回值,失败必须抛出才算失败
            raise AssertionError("检查失败: " + str(name))

    return ok


def contains(name, seq, item):
    ok = item in seq
    _results.append((PASS if ok else FAIL, name))
    print(f"  [{'通过' if ok else '失败'}] {name}")
    return ok


# ==================== 假响应 ====================


class FakeJsonResp:
    """非流式响应：.json() 直接给完整结果。"""

    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class FakeStreamResp:
    """流式响应：iter_lines() 按 SSE 行吐。"""

    status_code = 200

    def __init__(self, lines):
        self._lines = lines

    def iter_lines(self, decode_unicode=True):
        return iter(self._lines)


def sse(payload):
    return "data: " + json.dumps(payload, ensure_ascii=False)


def normal_payload(text="完整回答", tool_calls=None, tokens=9):
    return {
        "choices": [{"message": {"content": text, "tool_calls": tool_calls or []}}],
        "usage": {"total_tokens": tokens},
    }


# ==================== A 组：model_client 流式解析 ====================


def test_stream_text_deltas():
    """正文增量：on_delta 按顺序收到每个碎片，返回结构与非流式一致。"""
    lines = [
        sse({"choices": [{"delta": {"content": "你"}}]}),
        sse({"choices": [{"delta": {"content": "好"}}]}),
        sse({"choices": [{"delta": {"content": "世界"}}]}),
        sse({"choices": [], "usage": {"total_tokens": 7}}),
        "data: [DONE]",
    ]
    model_client.requests.post = lambda *a, **k: FakeStreamResp(lines)
    deltas = []
    out = model_client.chat([{"role": "user", "content": "hi"}], on_delta=deltas.append)
    check("A1 流式正文累积", out["text"], "你好世界")
    check("A2 增量顺序与内容", deltas, ["你", "好", "世界"])
    check("A3 流式也拿得到 tokens", out["tokens"], 7)
    check("A4 无工具调用", out["tool_calls"], [])
    check("A4a 流式 TTFT 非负", out["ttft_seconds"] >= 0, True)


def test_stream_utf8_without_charset():
    """SSE 没声明 charset 时也必须按 UTF-8 解码中文正文和工具参数。"""
    payloads = [
        {"choices": [{"delta": {"content": "好的，读取计划.md"}}]},
        {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "call_cn", "type": "function",
             "function": {"name": "read_file",
                          "arguments": '{"path":"计划.md"}'}}
        ]}}]},
    ]
    raw_lines = [
        ("data: " + json.dumps(item, ensure_ascii=False)).encode("utf-8")
        for item in payloads
    ] + [b"data: [DONE]"]

    class CharsetlessStreamResp:
        status_code = 200
        encoding = "ISO-8859-1"

        def iter_lines(self, decode_unicode=True):
            if decode_unicode:
                return iter(line.decode(self.encoding) for line in raw_lines)
            return iter(raw_lines)

    model_client.requests.post = lambda *a, **k: CharsetlessStreamResp()
    out = model_client.chat(
        [{"role": "user", "content": "读取计划.md"}],
        tools=[],
        on_delta=lambda text: None,
    )

    check("A5 UTF-8 中文正文不乱码", out["text"], "好的，读取计划.md")
    check(
        "A6 UTF-8 中文工具参数不乱码",
        out["tool_calls"][0]["function"]["arguments"],
        '{"path":"计划.md"}',
    )


def test_stream_tool_call_assembly():
    """tool_calls 增量：arguments 分片要拼回完整 JSON 字符串。"""
    lines = [
        sse({"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "call_1", "type": "function",
             "function": {"name": "read_note", "arguments": ""}}]}}]}),
        sse({"choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": "{\"path\":"}}]}}]}),
        sse({"choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": "\"a.md\"}"}}]}}]}),
        "data: [DONE]",
    ]
    model_client.requests.post = lambda *a, **k: FakeStreamResp(lines)
    out = model_client.chat([{"role": "user", "content": "hi"}], tools=[], on_delta=lambda t: None)
    want = [{"id": "call_1", "type": "function",
             "function": {"name": "read_note", "arguments": "{\"path\":\"a.md\"}"}}]
    check("A7 流式 tool_calls 拼装", out["tool_calls"], want)
    check("A7a 工具增量 TTFT 非负", out["ttft_seconds"] >= 0, True)


def test_stream_fallback_on_400():
    """服务不支持 stream（4xx）→ 自动退化成非流式，且退化请求里不能再带 stream 参数。"""
    bodies = []

    def fake_post(url, json=None, **kwargs):
        bodies.append(json)
        if json.get("stream"):
            fake = FakeJsonResp({})
            fake.status_code = 400
            fake.text = "stream unsupported"
            return fake
        return FakeJsonResp(normal_payload("退化成功"))

    model_client.requests.post = fake_post
    deltas = []
    out = model_client.chat([{"role": "user", "content": "hi"}], on_delta=deltas.append)
    check("A8 400 后退化拿到回答", out["text"], "退化成功")
    check("A9 退化请求不带 stream", ("stream" in bodies[-1]), False)
    check("A10 退化时没有假增量", deltas, [])
    check("A10a 退化没有 TTFT", out["ttft_seconds"], None)


# ==================== B 组：agent_loop emit 钩子 ====================


def install_direct_fake():
    """direct 档假模型：一段正文分两个增量吐出来。"""
    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kw):
        if on_delta:
            on_delta("直接")
            on_delta("回答")
        return {"text": "直接回答", "tool_calls": [], "tokens": 5, "seconds": 0.1}
    model_client.chat = fake_chat


def install_react_fake():
    """react 档假模型：第 1 轮调工具，第 2 轮给答案（带增量）。

    工具名必须是 tools.REGISTRY 里真实、且 auto 放行的读工具（这里用 read_file）：
    ToolRuntime 先按能力表解析再执行，未登记的名字会在 executor 之前就被判
    denied（tools.run_tool 的替身根本轮不到跑），执行本身仍由替身返回定值、不碰磁盘。
    """
    calls = {"n": 0}

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"text": "", "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": "read_file", "arguments": "{\"path\": \"a.md\"}"}}],
                "tokens": 6, "seconds": 0.1}
        if on_delta:
            on_delta("文件")
            on_delta("内容")
        return {"text": "文件内容", "tool_calls": [], "tokens": 6, "seconds": 0.1}
    model_client.chat = fake_chat
    return calls


def test_emit_direct_mode():
    """direct 档：delta 事件要出现，返回结构与不传 emit 时完全一致。"""
    config.LOOP_MODE = "direct"
    install_direct_fake()
    events = []
    out = agent_loop.run("你好", verbose=False, emit=events.append)
    types = [e.get("type") for e in events]
    contains("B1 direct 有 delta 事件", types, "delta")
    check("B2 direct 答案不变", out["answer"], "直接回答")
    check("B3 返回结构兼容（有 answer/trace_id）",
          ("answer" in out) and ("trace_id" in out), True)

    out2 = agent_loop.run("你好", verbose=False)      # 不传 emit = 老行为
    check("B4 不传 emit 不报错、答案一致", out2["answer"], "直接回答")


def test_emit_react_mode():
    """react 档：tool_start / tool_result / delta 都要发，顺序对。"""
    config.LOOP_MODE = "react"
    install_react_fake()
    origin_run_tool = tools.run_tool
    tools.run_tool = lambda name, args: "工具返回的文件内容"
    try:
        events = []
        out = agent_loop.run("看看笔记目录", verbose=False, emit=events.append)
    finally:
        tools.run_tool = origin_run_tool

    types = [e.get("type") for e in events]
    contains("B5 react 有 tool_start", types, "tool_start")
    contains("B6 react 有 tool_result", types, "tool_result")
    contains("B7 react 有 delta 事件", types, "delta")
    check("B8 tool_start 带工具名", events[types.index("tool_start")].get("name"), "read_file")
    check("B9 答案正确", out["answer"], "文件内容")
    # delta 事件必须在 tool_result 之后（第 2 轮才出正文）
    check("B10 delta 在工具结果之后",
          types.index("delta") > types.index("tool_result"), True)


def test_emit_action_and_plan_events():
    """调度事件：action 必发；plan 模式下要有 plan 事件带步骤。"""
    config.LOOP_MODE = "plan"
    calls = install_react_fake()

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kw):
        calls["n"] += 1
        if calls["n"] == 1:   # PLAN 调用：吐步骤 JSON（不发增量）
            return {"text": "{\"steps\": [\"第一步\", \"第二步\"]}",
                    "tool_calls": [], "tokens": 8, "seconds": 0.1}
        return {"text": "", "tool_calls": [], "tokens": 6, "seconds": 0.1}

    model_client.chat = fake_chat
    events = []
    out = agent_loop.run("先查A再查B", verbose=False, emit=events.append)
    types = [e.get("type") for e in events]
    contains("B11 有 action 事件", types, "action")
    contains("B12 有 plan 事件", types, "plan")
    plan_evt = events[types.index("plan")]
    check("B13 plan 带两个步骤", plan_evt.get("steps"), ["第一步", "第二步"])
    check("B14 返回结构兼容", "plan" in out, True)


# ==================== C 组：/agent/stream 接口 ====================


def test_agent_stream_endpoint():
    """接口：SSE 帧顺序 session → delta×2 → done；done 里带全量 outcome。"""
    from fastapi.testclient import TestClient
    import auth_store
    import main

    # 走真账号体系拿 token（不碰 .env）：现造一张一次性邀请码 + 一个一次性账号
    import time as _time
    code = f"STREAM-TEST-{_time.time_ns() % 10 ** 8}"
    auth_store.create_invite(code, max_uses=1, note="流式接口测试")
    uname = f"st_{_time.time_ns() % 10 ** 7}"
    token = auth_store.register(uname, "pass123456", code)["token"]
    headers = {"Authorization": f"Bearer {token}"}

    captured = {}

    def fake_run(
        text, history=None, resume_answer=None, verbose=True, emit=None, skill=None, **kwargs
    ):
        captured.update(kwargs)
        captured["resume_answer"] = resume_answer
        if emit:
            emit({"type": "delta", "text": "你"})
            emit({"type": "delta", "text": "好"})
        return {
            "answer": "你好", "rounds": 1, "stopped_by": "done",
            "tool_trace": [], "tokens": 5, "seconds": 0.2,
            "trace_id": "t-test", "mode": "direct", "plan": [],
            "reflections": [], "replans": 0, "complexity": 0,
            "actions": [], "ask": None,
        }

    origin_run = agent_loop.run
    agent_loop.run = fake_run
    client = TestClient(main.app, raise_server_exceptions=False)
    resp = client.post("/agent/stream", json={"text": "你好"}, headers=headers)

    check("C1 状态码 200", resp.status_code, 200)
    check("C2 Content-Type 是 text/event-stream",
          resp.headers.get("content-type", "").startswith("text/event-stream"), True)
    frames = [line[len("data: "):] for line in resp.text.split("\n\n")
              if line.startswith("data: ")]
    parsed = [json.loads(f) for f in frames]
    types = [p.get("type") for p in parsed]
    contains("C3 有 session 帧", types, "session")
    check("C4 session 带会话编号", bool(parsed[types.index("session")].get("session_id")), True)
    check("C5 有两帧 delta", types.count("delta"), 2)
    contains("C6 最后一帧是 done", types[-1:], "done")
    done = parsed[-1]
    check("C7 done 带全量回答", done.get("answer"), "你好")
    check("C8 done 带会话编号", bool(done.get("session_id")), True)
    check("C9 done 带 trace_id", done.get("trace_id"), "t-test")
    check("C10 HTTP 桥接传入 session_id", captured.get("session_id"), done.get("session_id"))
    check("C10a HTTP 桥接传入认证 owner", captured.get("owner_id"), uname)

    resume_resp = client.post(
        "/agent/stream",
        json={
            "text": "计划.md",
            "session_id": done.get("session_id"),
            "resume_run_id": "run-paused",
            "resume_answer": "计划.md",
        },
        headers=headers,
    )
    check("C11 恢复请求仍成功", resume_resp.status_code, 200)
    check("C12 HTTP 桥接传入 resume_run_id", captured.get("resume_run_id"), "run-paused")
    check("C13 HTTP 桥接传入 resume_answer", captured.get("resume_answer"), "计划.md")
    agent_loop.run = origin_run


# ==================== D 组：StreamCollector 拼装器 ====================


def test_collector_content_and_usage():
    """正文累积 + 末尾 usage/finish_reason 记账。"""
    from stream_collector import StreamChunk, StreamCollector

    c = StreamCollector()
    c.feed(StreamChunk(delta_content="你"))
    c.feed(StreamChunk(delta_content="好"))
    c.feed(StreamChunk(usage={"total_tokens": 12}, finish_reason="stop"))
    out = c.build()
    check("D1 正文累积", out["content"], "你好")
    check("D2 usage 记账", out["usage"], {"total_tokens": 12})
    check("D3 finish_reason 记账", out["finish_reason"], "stop")
    check("D4 无工具调用", out["tool_calls"], [])


def test_collector_parallel_tool_calls():
    """并行两个工具、参数分片交错到达——必须按 index 归位，不能串味。

    这正是 len/max 下标写法必挂的场景：交替分片会被全部串到最后一个调用里。
    """
    from stream_collector import StreamChunk, StreamCollector

    c = StreamCollector()
    c.feed(StreamChunk(tool_call_index=0, tool_call_id="c1", tool_call_name="read_file"))
    c.feed(StreamChunk(tool_call_index=1, tool_call_id="c2", tool_call_name="search_files"))
    c.feed(StreamChunk(tool_call_index=0, delta_tool_call_args='{"path":'))
    c.feed(StreamChunk(tool_call_index=1, delta_tool_call_args='{"query":'))
    c.feed(StreamChunk(tool_call_index=0, delta_tool_call_args='"a.md"}'))
    c.feed(StreamChunk(tool_call_index=1, delta_tool_call_args='"计划"}'))

    out = c.build()
    check("D5 并行调用数量", len(out["tool_calls"]), 2)
    check("D6 第一个调用参数归位", out["tool_calls"][0]["function"]["arguments"], '{"path":"a.md"}')
    check("D7 第二个调用参数归位", out["tool_calls"][1]["function"]["arguments"], '{"query":"计划"}')
    check("D8 id 跟着 index 走", (out["tool_calls"][0]["id"], out["tool_calls"][1]["id"]),
          ("c1", "c2"))


def test_collector_name_split_and_edge():
    """工具名分片要累积；缺 id 时 build 兜底补 call_N；空收集器判断。"""
    from stream_collector import StreamChunk, StreamCollector

    c = StreamCollector()
    c.feed(StreamChunk(tool_call_index=0, tool_call_name="read_"))
    c.feed(StreamChunk(tool_call_index=0, tool_call_name="file"))
    c.feed(StreamChunk(tool_call_index=0, delta_tool_call_args="{}"))
    out = c.build()
    check("D9 工具名分片累积", out["tool_calls"][0]["function"]["name"], "read_file")
    check("D10 缺 id 兜底 call_0", out["tool_calls"][0]["id"], "call_0")

    empty = StreamCollector()
    check("D11 空收集器判定", empty.is_empty, True)
    c2 = StreamCollector()
    c2.feed(StreamChunk(delta_content="x"))
    check("D12 有正文不算空", c2.is_empty, False)


# ==================== E 组：agent_stream 异步流式接口 ====================


def test_run_stream_async():
    """async for 消费：delta 块实时吐，末块 done 带全量 outcome；出错给 error 块。"""
    import asyncio
    import agent_stream

    captured = {}

    def fake_run(text, history=None, resume_answer=None, verbose=True, emit=None, **kwargs):
        captured.update(kwargs)
        if emit:
            emit({"type": "delta", "text": "你"})
            emit({"type": "delta", "text": "好"})
        return {
            "answer": "你好", "rounds": 1, "stopped_by": "done", "tool_trace": [],
            "tokens": 5, "seconds": 0.2, "trace_id": "t-async", "mode": "direct",
            "plan": [], "reflections": [], "replans": 0, "complexity": 0,
            "actions": [], "ask": None,
        }

    origin_run = agent_loop.run
    agent_loop.run = fake_run

    async def collect():
        chunks = []
        async for c in agent_stream.run_stream("你好"):
            chunks.append(c)
        return chunks

    async def collect_error():
        def boom(*a, **kw):
            raise model_client.ModelError("模型挂了")
        agent_loop.run = boom
        return [c async for c in agent_stream.run_stream("你好")]

    try:
        chunks = asyncio.run(collect())
        err_chunks = asyncio.run(collect_error())
    finally:
        agent_loop.run = origin_run

    types = [c.get("type") for c in chunks]
    check("E1 实时吐两个 delta", types.count("delta"), 2)
    check("E2 末块是 done", types[-1], "done")
    check("E3 done 带全量回答", chunks[-1].get("answer"), "你好")
    check("E4 done 带 trace_id", chunks[-1].get("trace_id"), "t-async")
    check("E4b 异步桥接保留恢复参数", captured.get("resume_run_id"), None)

    check("E5 模型挂了给 error 块", err_chunks[-1].get("type"), "error")
    contains("E6 error 带人话提示", err_chunks[-1].get("message", ""), "模型挂了")


# ==================== 汇总 ====================


def main():
    print("\n=== A 组：model_client 流式解析 ===")
    test_stream_text_deltas(None)
    test_stream_utf8_without_charset()
    test_stream_tool_call_assembly()
    test_stream_fallback_on_400()

    print("\n=== B 组：agent_loop emit 钩子 ===")
    test_emit_direct_mode()
    test_emit_react_mode()
    test_emit_action_and_plan_events()

    print("\n=== C 组：/agent/stream 接口 ===")
    test_agent_stream_endpoint()

    print("\n=== D 组：StreamCollector 拼装器 ===")
    test_collector_content_and_usage()
    test_collector_parallel_tool_calls()
    test_collector_name_split_and_edge()

    print("\n=== E 组：agent_stream 异步流式接口 ===")
    test_run_stream_async()

    n_pass = sum(1 for s, _ in _results if s == PASS)
    n_fail = sum(1 for s, _ in _results if s == FAIL)
    n_skip = sum(1 for s, _ in _results if s == SKIP)
    print("\n" + "=" * 50)
    print(f"结果：{n_pass} 通过 / {n_fail} 失败 / {n_skip} 跳过")
    if n_fail:
        for s, name in _results:
            if s == FAIL:
                print("  失败：", name)
    raise SystemExit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
