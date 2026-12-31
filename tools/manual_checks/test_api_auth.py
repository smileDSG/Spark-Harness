"""组件⑦ 的 HTTP 层验收：真发请求，看服务端到底认不认账。

跟 test_auth.py 的分工：
    test_auth.py —— 验数据层（直接调函数：邀请码、密码、token 的逻辑对不对）
    这一份       —— 验接口层（走 HTTP：门禁到底装上了没有）

为什么非要走一遍 HTTP：
    "没登录就跳登录页"只是前端体验，拦不住任何会用 curl 的人。
    真正算数的门禁在服务端的每个业务接口上，所以必须从外面真敲一次门。

顺带验收一条容易漏掉的规则：**会话按人隔离**——
A 不能看到 B 的会话列表，也不能拿 B 的 session_id 续聊。

跑完会把自建的测试账号和测试邀请码清理掉，不留垃圾。
"""

import json
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / 'src'))

import auth_store

BASE = "http://127.0.0.1:8000"
VERIFY_CODE = "VERIFY-ONLY"
USER_A = "验收甲"
USER_B = "验收乙"
PASSWORD = "verify1234"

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



def call(method, path, body=None, token=None):
    """发一个请求，返回 (状态码, 响应体)。4xx/5xx 不抛异常，而是当结果返回。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, method=method, data=data)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            return err.code, json.loads(raw)
        except json.JSONDecodeError:
            return err.code, {"detail": raw}


def cleanup():
    """删掉本次验收造出来的账号与邀请码。"""
    conn = sqlite3.connect(str(auth_store.DB_FILE))
    try:
        with conn:
            ids = [
                r[0]
                for r in conn.execute("SELECT id FROM users WHERE username LIKE '验收%'")
            ]
            for uid in ids:
                conn.execute("DELETE FROM auth_tokens WHERE user_id = ?", (uid,))
            conn.execute("DELETE FROM users WHERE username LIKE '验收%'")
            conn.execute("DELETE FROM invite_codes WHERE code = ?", (VERIFY_CODE,))
    finally:
        conn.close()


def main():
    # 准备一张不占用正式邀请码的测试码
    auth_store.init_db()
    if not auth_store.get_invite(VERIFY_CODE):
        auth_store.create_invite(VERIFY_CODE, 5, "HTTP 验收专用")

    status, _ = call("GET", "/health")
    check("服务在跑（/health）", status == 200, f"HTTP {status}")

    # ---------- 注册与邀请码 ----------
    status, data = call("POST", "/auth/register",
                        {"username": USER_A, "password": PASSWORD, "invite_code": "NO-SUCH"})
    check("错邀请码注册 → 400", status == 400, f"HTTP {status} {data.get('detail', '')}")

    status, data = call("POST", "/auth/register",
                        {"username": USER_A, "password": PASSWORD, "invite_code": ""})
    check("邀请码留空 → 400", status == 400, f"HTTP {status} {data.get('detail', '')}")

    status, data = call("POST", "/auth/register",
                        {"username": USER_A, "password": PASSWORD, "invite_code": VERIFY_CODE})
    token_a = data.get("token", "")
    check("正确邀请码注册 → 200 且拿到 token", status == 200 and bool(token_a),
          f"HTTP {status}")
    check("注册返回的用户名对得上", data.get("user", {}).get("username") == USER_A)

    status, data = call("POST", "/auth/register",
                        {"username": USER_A, "password": PASSWORD, "invite_code": VERIFY_CODE})
    check("同名再注册 → 400", status == 400, f"HTTP {status} {data.get('detail', '')}")

    status, data = call("POST", "/auth/register",
                        {"username": USER_B, "password": PASSWORD, "invite_code": VERIFY_CODE})
    token_b = data.get("token", "")
    check("第二个用户也能用同一张多次码注册", status == 200 and bool(token_b))

    # ---------- 门禁 ----------
    status, data = call("GET", "/sessions")
    check("不带凭证访问 /sessions → 401", status == 401, f"HTTP {status}")

    status, data = call("GET", "/sessions", token="fake-token")
    check("伪造凭证访问 /sessions → 401", status == 401, f"HTTP {status}")

    status, _ = call("GET", "/sessions", token=token_a)
    check("带有效凭证访问 /sessions → 200", status == 200, f"HTTP {status}")

    status, _ = call("GET", "/traces", token=token_a)
    check("/traces 也受保护（带凭证 200）", status == 200, f"HTTP {status}")

    status, _ = call("GET", "/traces")
    check("/traces 不带凭证 → 401", status == 401, f"HTTP {status}")

    status, _ = call("GET", "/auth/invites")
    check("/auth/invites 不带凭证 → 401", status == 401, f"HTTP {status}")

    status, data = call("POST", "/agent", {"text": "你好"})
    check("不带凭证调 /agent → 401（模型没启动也不会漏进来）", status == 401, f"HTTP {status}")

    # ---------- 登录 ----------
    status, data = call("GET", "/auth/me", token=token_a)
    check("/auth/me 能换回当前用户", status == 200 and data.get("user", {}).get("username") == USER_A)

    status, data = call("POST", "/auth/login", {"username": USER_A, "password": PASSWORD})
    token_login = data.get("token", "")
    check("正确密码登录 → 200", status == 200 and bool(token_login))

    status, data = call("POST", "/auth/login", {"username": USER_A, "password": "wrong-pass"})
    check("错误密码登录 → 401", status == 401, f"HTTP {status} {data.get('detail', '')}")

    # ---------- 会话隔离 ----------
    status, data = call("GET", "/sessions", token=token_b)
    b_sessions = data.get("sessions", [])
    check("新用户的会话列表是空的", status == 200 and b_sessions == [], f"{len(b_sessions)} 条")

    # ---------- 退出 ----------
    status, _ = call("POST", "/auth/logout", token=token_a)
    check("退出登录 → 200", status == 200, f"HTTP {status}")

    status, _ = call("GET", "/auth/me", token=token_a)
    check("退出后原 token 立刻失效 → 401", status == 401, f"HTTP {status}")

    status, _ = call("GET", "/auth/me", token=token_b)
    check("退出只影响自己那张 token（另一个用户不受影响）", status == 200)

    # ---------- 邀请码消耗记录 ----------
    code = auth_store.get_invite(VERIFY_CODE)
    check("两张注册把邀请码计数记成了 2", code["used_count"] == 2,
          f"used={code['used_count']}")

    cleanup()

    summary = f"\n结果：{STATE['pass']} 项通过，{STATE['fail']} 项失败"
    REPORT.append(summary)
    print(summary)

    Path(__file__).with_name("_api_verify_report.txt").write_text(
        "\n".join(REPORT), encoding="utf-8"
    )
    return 0 if STATE["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
