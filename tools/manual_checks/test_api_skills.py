"""技能系统 HTTP 验收：真发请求，看技能这条路通不通。

跟 test_api_files.py 同一套路：
    注册一个测试账号 → 拿 token → 从外面敲 /skills 和 /agent。

验收四件事：
    1. 门禁：没登录 / 假 token → 401
    2. 技能清单：/skills 返回 3 个技能、默认 general、描述齐全
    3. 工具过滤：files 技能看不到写类工具，writing 技能看不到查类工具（纯逻辑，直接查 tools）；
       技能提示词确实进了发给模型的消息里（走 _build_prompt_messages）
    4. 端到端：skill=files 真跑一次 agent，所有工具调用都必须落在 files 范围内；
       不带 skill（通用助手）不受限。这一段需要 8080 的模型服务，
       没起服务会自动跳过并说明（跟 test_loop.py 的 B 组一个规矩）。

跑完清掉测试账号、token 和它产生的会话，不留垃圾。
"""

import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / 'src'))

import agent_loop
import auth_store
import session_store
import tools

BASE = "http://127.0.0.1:8000"
VERIFY_CODE = "VERIFY-SKILL"
USER = "验收技能"
PASSWORD = "verify1234"

FILES_TOOLS = {"list_files", "read_file", "glob_files", "search_files"}
WRITING_TOOLS = {"read_file", "write_note", "edit_file", "append_file"}
ALL_TOOLS = set(tools.REGISTRY.keys())

REPORT = []
STATE = {"pass": 0, "fail": 0, "skip": 0}


def check(name, ok, extra=""):
    STATE["pass" if ok else "fail"] += 1
    line = f"{'[通过]' if ok else '[失败]'} {name}"
    if extra:
        line += f"   → {extra}"
    REPORT.append(line)
    print(line)
    if not ok and "pytest" in sys.modules:  # pytest 不看汇总返回值,失败必须抛出
        raise AssertionError("检查失败: " + str(name))



def skip(name, why):
    """需要模型服务的项，服务没起就跳过 —— 不算失败，但要看得见。"""
    STATE["skip"] += 1
    REPORT.append(f"[跳过] {name}")
    print(f"[跳过] {name} —— {why}")


def model_alive():
    """8080 上的本地模型服务在不在（跟 test_loop.py 用同一招）。"""
    try:
        import model_client
        model_client.ask_model("ping")
        return True
    except Exception:
        return False


def call(method, path, body=None, token=None, timeout=180):
    """JSON 请求，返回 (状态码, 响应体)。4xx/5xx 不抛异常，当结果返回。"""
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
    """删掉测试账号、token，以及它产生的会话。"""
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
        pass  # 会话清理失败不阻塞验收，按 owner 隔离本就不影响他人


def main():
    auth_store.init_db()
    if not auth_store.get_invite(VERIFY_CODE):
        auth_store.create_invite(VERIFY_CODE, 5, "技能验收专用")

    # 等服务起来（最多等 15 秒）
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
        print("服务没起来，后面没法验。")
        sys.exit(1)

    status, data = call("POST", "/auth/register",
                        {"username": USER, "password": PASSWORD, "invite_code": VERIFY_CODE})
    token = data.get("token", "")
    check("注册测试账号拿到 token", status == 200 and bool(token), f"HTTP {status}")
    if not token:
        print("拿不到 token，后面没法验。")
        sys.exit(1)

    try:
        # ---------- 门禁：没登录不许看技能 ----------
        status, _ = call("GET", "/skills", timeout=10)
        check("未登录访问 /skills → 401", status == 401, f"HTTP {status}")

        status, _ = call("GET", "/skills", token="fake-token", timeout=10)
        check("假 token 访问 /skills → 401", status == 401, f"HTTP {status}")

        # ---------- 技能清单 ----------
        status, data = call("GET", "/skills", token=token, timeout=10)
        skills = data.get("skills", [])
        ids = [s["id"] for s in skills]
        check("/skills → 200 且默认技能是 general",
              status == 200 and data.get("default") == "general", f"HTTP {status}")
        check("  返回 3 个技能（general/files/writing）",
              sorted(ids) == ["files", "general", "writing"], f"got {ids}")
        check("  每个技能有名称和一句话描述",
              all(s.get("name") and s.get("description") for s in skills))

        # ---------- 工具过滤（纯逻辑层） ----------
        check("get_tool_specs(None) = 全部工具",
              set(t["function"]["name"] for t in tools.get_tool_specs(None)) == ALL_TOOLS)
        check("get_tool_specs('general') = 全部工具",
              set(t["function"]["name"] for t in tools.get_tool_specs("general")) == ALL_TOOLS)

        files_specs = {t["function"]["name"] for t in tools.get_tool_specs("files")}
        check("files 技能只有查类工具", files_specs == FILES_TOOLS, f"got {files_specs}")
        check("  files 技能不含写类工具",
              not files_specs & {"write_note", "edit_file", "append_file"})

        writing_specs = {t["function"]["name"] for t in tools.get_tool_specs("writing")}
        check("writing 技能只有读写创作工具", writing_specs == WRITING_TOOLS,
              f"got {writing_specs}")
        check("  writing 技能不含搜索/列目录工具",
              not writing_specs & {"list_files", "glob_files", "search_files"})

        check("is_valid_skill 放行 None/三个技能",
              all(tools.is_valid_skill(x) for x in [None, "general", "files", "writing"]))
        check("is_valid_skill 拦下陌生技能", not tools.is_valid_skill("hack"))

        check("files 技能带提示词、general 不带",
              bool(tools.get_skill_prompt("files")) and tools.get_skill_prompt("general") == "")

        # 技能提示词要真的进到发给模型的消息里。这里直接走 _build_prompt_messages ——
        # 它就是 agent_loop 每轮拼上下文的那条路，比单独测某个拼串函数更贴近真实。
        state = agent_loop.AgentState(goal="整理笔记目录")
        messages = agent_loop._build_prompt_messages(state, None, history=[], skill="files")
        blob = "\n".join(m["content"] for m in messages if isinstance(m.get("content"), str))
        check("技能提示词真的进了发给模型的消息",
              tools.get_skill_prompt("files") in blob and agent_loop.SYSTEM_PROMPT in blob)
        general_messages = agent_loop._build_prompt_messages(
            agent_loop.AgentState(goal="整理笔记目录"), None, history=[], skill="general")
        general_blob = "\n".join(
            m["content"] for m in general_messages if isinstance(m.get("content"), str))
        check("  通用助手不带任何技能提示词",
              tools.get_skill_prompt("files") not in general_blob)

        # ---------- 非法技能 HTTP 拦截 ----------
        status, data = call("POST", "/agent", {"text": "hi", "skill": "hack"},
                            token=token, timeout=10)
        check("非法技能发 /agent → 400 且带中文提示",
              status == 400 and "没有这个技能" in data.get("detail", ""),
              f"HTTP {status} {data.get('detail', '')}")

        # ---------- 端到端：技能真的管住了模型 ----------
        if not model_alive():
            skip("skill=files 跑通 agent", "模型服务没起来（先跑 start-spark.bat）")
            skip("不带 skill 跑通 agent", "模型服务没起来（先跑 start-spark.bat）")
        else:
            status, out = call("POST", "/agent",
                               {"text": "帮我看看笔记目录里都有哪些文件", "skill": "files"},
                               token=token, timeout=240)
            used = [t["tool"] for t in out.get("tool_trace", []) if t.get("action") == "tool"]
            check("skill=files 跑通 agent → 200", status == 200, f"HTTP {status}")
            check("  所有工具调用都在 files 范围内",
                  set(used) <= FILES_TOOLS, f"used {used}")
            check("  有正常回答", bool(out.get("answer", "").strip()))

            status, out = call("POST", "/agent",
                               {"text": "帮我看看笔记目录里都有哪些文件"},
                               token=token, timeout=240)
            used2 = [t["tool"] for t in out.get("tool_trace", []) if t.get("action") == "tool"]
            check("不带 skill（通用助手）→ 200 且不设限",
                  status == 200 and set(used2) <= ALL_TOOLS, f"HTTP {status}")
    finally:
        cleanup(token)

    total = STATE["pass"] + STATE["fail"] + STATE["skip"]
    print(f"\n共 {total} 项，通过 {STATE['pass']}，失败 {STATE['fail']}，跳过 {STATE['skip']}")
    if STATE["fail"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
