"""多轮记忆验收：跨请求的历史真的进模型上下文了吗。

三层验收：
    1. 纯函数层（不依赖服务）：_history_block 的取舍逻辑
       —— 空历史、轮数截断、字符预算、垃圾角色跳过
    2. 组件级（不依赖服务、不依赖模型）：把 model_client.chat 换成假实现，
       跑两轮 run()，断言第二轮发给模型的 messages 里确实带着第一轮的历史。
       —— 这才是"注入机制"本身的验收；模型记不记得住是另一回事，
       4B 模型能力不稳，拿它当断言是 flaky 测试。
    3. HTTP 冒烟（需要服务 + 模型）：真实两轮对话走通，回答非空。
       模型是否复述第一轮内容作为观察项打印，不硬断言。

跑完清掉测试账号、token 和会话，不留垃圾。
"""

import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))

import agent_loop
import auth_store
import session_store

BASE = "http://127.0.0.1:8000"
VERIFY_CODE = "VERIFY-MEMORY"
USER = "验收记忆"
PASSWORD = "memory1234"

REPORT = []
STATE = {"pass": 0, "fail": 0}


def check(name, ok, extra=""):
    STATE["pass" if ok else "fail"] += 1
    line = f"{'[通过]' if ok else '[失败]'} {name}"
    if extra:
        line += f"   → {extra}"
    REPORT.append(line)
    print(line)
    if not ok and "pytest" in sys.modules:  # pytest 不看汇总返回值,失败必须抛出
        raise AssertionError("检查失败: " + str(name))



def call(method, path, body=None, token=None, timeout=180):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, method=method, data=data)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            return err.code, json.loads(raw)
        except json.JSONDecodeError:
            return err.code, {"detail": raw}


def cleanup(token):
    conn = sqlite3.connect(str(auth_store.DB_FILE))
    try:
        with conn:
            row = conn.execute("SELECT id FROM users WHERE username = ?", (USER,)).fetchone()
            if row:
                conn.execute("DELETE FROM auth_tokens WHERE user_id = ?", (row[0],))
                conn.execute("DELETE FROM users WHERE id = ?", (row[0],))
            conn.execute("DELETE FROM invite_codes WHERE code = ?", (VERIFY_CODE,))
    finally:
        conn.close()
    try:
        sconn = sqlite3.connect(str(session_store.DB_FILE), timeout=5)
        try:
            with sconn:
                sconn.execute("DELETE FROM sessions WHERE owner = ?", (USER,))
        finally:
            sconn.close()
    except sqlite3.Error:
        pass


def test_history_block():
    """纯函数层：不依赖服务，先把取舍逻辑钉死。"""
    check("_history_block(None) 返回空", agent_loop._history_block(None) == [])
    check("_history_block([]) 返回空", agent_loop._history_block([]) == [])

    hist = [
        {"role": "user", "content": "第一问"},
        {"role": "assistant", "content": "第一答"},
        {"role": "user", "content": "第二问"},
        {"role": "assistant", "content": "第二答"},
    ]
    block = agent_loop._history_block(hist, rounds=5, char_budget=10000)
    check("一问一答原样保留、顺序不变",
          [m["role"] for m in block] == ["user", "assistant", "user", "assistant"]
          and block[-1]["content"] == "第二答",
          f"got {block}")

    # 5 轮一问一答（user 在前），只留最近 2 轮 = 4 条
    five = []
    for i in range(1, 6):
        five.append({"role": "user", "content": f"问{i}"})
        five.append({"role": "assistant", "content": f"答{i}"})
    block2 = agent_loop._history_block(five, rounds=2, char_budget=10000)
    check("只保留最近 2 轮（4 条）",
          len(block2) == 4
          and [m["content"] for m in block2] == ["问4", "答4", "问5", "答5"],
          f"got {[m['content'] for m in block2]}")

    # 字符预算：总量超了从最早开始丢
    big = [
        {"role": "user", "content": "早" * 500},
        {"role": "assistant", "content": "早答" * 500},
        {"role": "user", "content": "新问题"},
    ]
    block3 = agent_loop._history_block(big, rounds=5, char_budget=600)
    check("超字符预算时丢最早、留最近", block3 == [{"role": "user", "content": "新问题"}],
          f"got {block3}")

    oversized_latest = [{"role": "user", "content": "最新目标：" + "关键内容" * 200}]
    block5 = agent_loop._history_block(oversized_latest, rounds=5, char_budget=40)
    check("最新单条超预算时保留截断消息",
          len(block5) == 1
          and block5[0]["role"] == "user"
          and len(block5[0]["content"]) <= 40
          and block5[0]["content"].startswith("最新目标")
          and "截断" in block5[0]["content"],
          f"got {block5}")

    # 垃圾数据：空内容跳过、system/tool 角色跳过（不回放、也不规整成 user）
    dirty = [
        {"role": "user", "content": "  "},
        {"role": "system", "content": "不该出现"},
        {"role": "tool", "content": "工具摘要也不该出现"},
        {"role": "user", "content": "正常问题"},
    ]
    block4 = agent_loop._history_block(dirty, rounds=5, char_budget=10000)
    check("空内容、system/tool 角色都跳过",
          len(block4) == 1 and block4[0] == {"role": "user", "content": "正常问题"},
          f"got {block4}")


def test_injection_without_model():
    """组件级：patch 掉模型，证明历史真的进了 messages。

    用假 chat 的好处：不依赖真实模型（快、稳），而且能直接看到
    发给模型的完整 messages —— 这是"注入机制"最直接的证据。
    """
    calls = []

    def fake_chat(messages, **kw):
        calls.append(messages)
        return {"text": "好的", "tokens": 8, "tool_calls": None, "seconds": 0.01}

    original = agent_loop.model_client.chat
    agent_loop.model_client.chat = fake_chat
    try:
        agent_loop.run("第一轮问题", history=None, verbose=False)      # direct：无历史
        n1 = len(calls)
        hist = [
            {"role": "user", "content": "第一轮问题"},
            {"role": "assistant", "content": "第一轮回答"},
        ]
        agent_loop.run("第二轮问题", history=hist, verbose=False)      # direct：带历史
        n2 = len(calls)
        agent_loop.run("帮我看看笔记目录里有哪些文件",
                       history=hist, verbose=False)                     # react：带历史
        n3 = len(calls)
    finally:
        agent_loop.model_client.chat = original

    direct_msgs = calls[n1]
    roles = [m.get("role") for m in direct_msgs]
    check("direct 模式：历史进了模型上下文",
          any(m.get("content") == "第一轮问题" for m in direct_msgs)
          and any(m.get("content") == "第一轮回答" for m in direct_msgs),
          f"got {[m.get('content') for m in direct_msgs]}")
    check("direct 模式：顺序是 系统→历史→当前问题",
          roles == ["system", "user", "assistant", "user"], f"got {roles}")

    react_msgs = calls[n2] if n3 > n2 else None
    check("react 模式：历史同样注入",
          react_msgs is not None
          and any(m.get("content") == "第一轮问题" for m in react_msgs),
          f"got {None if react_msgs is None else [m.get('content') for m in react_msgs]}")

    # 有历史时不重复注入当前问题：当前问题只出现一次
    check("当前问题不被历史重复注入",
          sum(1 for m in direct_msgs if m.get("content") == "第二轮问题") == 1)


def test_http_smoke(token=""):
    """HTTP 冒烟：真实两轮对话走通。模型记不记得住只观察、不硬断言。

    token 由 main() 的注册/登录流程提供；pytest 下无法注入，直接跳过
    （否则收集阶段就报 fixture 解析错误）。
    """
    if "pytest" in sys.modules and not token:
        print("  [跳过] HTTP 冒烟需要独立运行（python test_memory.py），pytest 下无 token")
        return
    status, first = call("POST", "/agent", {"text": "我叫小明。"}, token=token, timeout=180)
    check("第一轮「我叫小明」→ 200", status == 200, f"HTTP {status}")
    sid = first.get("session_id", "")
    check("  拿到会话编号", bool(sid), f"session_id={sid!r}")
    if not sid:
        return

    status, second = call("POST", "/agent",
                          {"text": "我叫什么名字？", "session_id": sid}, token=token, timeout=180)
    answer = second.get("answer", "")
    check("第二轮「我叫什么名字？」→ 200 且有回答",
          status == 200 and bool(answer.strip()), f"HTTP {status}")
    print(f"  [观察] 模型记忆回答：{answer[:80]}")


def main():
    auth_store.init_db()
    if not auth_store.get_invite(VERIFY_CODE):
        auth_store.create_invite(VERIFY_CODE, 5, "记忆验收专用")

    # 第 1、2 层不依赖服务，先跑
    test_history_block()
    test_injection_without_model()

    # 第 3 层需要服务
    up = False
    for _ in range(15):
        try:
            status, _ = call("GET", "/health", timeout=5)
            if status == 200:
                up = True
                break
        except (urllib.error.URLError, OSError):
            time.sleep(1)
    check("服务在跑（/health）", up)
    if not up:
        print("\n服务没起来，HTTP 冒烟跳过（前两层已覆盖核心机制）。")
        print(f"共 {STATE['pass'] + STATE['fail']} 项，通过 {STATE['pass']}，失败 {STATE['fail']}")
        sys.exit(1)

    status, data = call("POST", "/auth/register",
                        {"username": USER, "password": PASSWORD, "invite_code": VERIFY_CODE})
    token = data.get("token", "")
    check("注册测试账号拿到 token", status == 200 and bool(token), f"HTTP {status}")
    if not token:
        print("拿不到 token，HTTP 冒烟跳过。")
        print(f"共 {STATE['pass'] + STATE['fail']} 项，通过 {STATE['pass']}，失败 {STATE['fail']}")
        sys.exit(1)

    try:
        test_http_smoke(token)
    finally:
        cleanup(token)

    print(f"\n共 {STATE['pass'] + STATE['fail']} 项，通过 {STATE['pass']}，失败 {STATE['fail']}")
    if STATE["fail"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
