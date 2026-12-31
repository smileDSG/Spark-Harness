"""移动端文件 API 的 HTTP 验收：真发请求，看服务端认不认账。

跟 test_api_auth.py 同一套路：
    注册一个测试账号 → 拿 token → 从外面敲每个端点。
    /api/files 四个口子（列目录 / 读 / 下载 / 上传）挨个验一遍，
    重点验两条安全线：
        1. 没登录 → 401（门禁装上没有）
        2. 路径越界 / 非法后缀 → 400（白名单生效没有）

跑完会清掉测试账号和上传的测试文件，不留垃圾。
"""

import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / 'src'))

import auth_store

BASE = "http://127.0.0.1:8000"
VERIFY_CODE = "VERIFY-ONLY"
USER = "验收文件"
PASSWORD = "verify1234"
UPLOAD_NAME = "验收上传.md"
UPLOAD_CONTENT = "第一行\n第二行\n第三行"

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
    """JSON 请求，返回 (状态码, 响应体)。4xx/5xx 不抛异常，当结果返回。"""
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


def call_raw(method, path, token=None, headers=None, body=None):
    """原始请求（下载/上传用），返回 (状态码, 响应字节)。"""
    req = urllib.request.Request(BASE + path, method=method, data=body)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def upload(token, filename, content, dir="", expect_status=200):
    """组一个 multipart 表单发上传，返回 (状态码, 响应体)。"""
    boundary = "----SparkTest" + uuid.uuid4().hex
    parts = []
    if dir:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="dir"\r\n\r\n{dir}\r\n'.encode()
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n".encode()
    )
    body = b"".join(parts) + content + f"\r\n--{boundary}--\r\n".encode()
    status, raw = call_raw(
        "POST",
        "/api/files/upload",
        token=token,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        body=body,
    )
    if status == expect_status and raw:
        try:
            return status, json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return status, raw
    return status, raw


def cleanup(token, files):
    """删掉测试账号、token，以及上传到 notes 里的测试文件。"""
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
    for rel in files:
        p = Path(__file__).resolve().parent.parent.parent / rel
        if p.exists():
            p.unlink()


def main():
    auth_store.init_db()
    if not auth_store.get_invite(VERIFY_CODE):
        auth_store.create_invite(VERIFY_CODE, 5, "文件 API 验收专用")

    # 等服务起来（最多等 15 秒）
    up = False
    for _ in range(15):
        try:
            status, _ = call("GET", "/health")
            if status == 200:
                up = True
                break
        except (urllib.error.URLError, OSError):
            time.sleep(1)
    check("服务在跑（/health）", up)

    status, data = call("POST", "/auth/register",
                        {"username": USER, "password": PASSWORD, "invite_code": VERIFY_CODE})
    token = data.get("token", "")
    check("注册测试账号拿到 token", status == 200 and bool(token), f"HTTP {status}")

    created_files = [f"notes/{UPLOAD_NAME}"]
    try:
        # ---------- 门禁：没登录不许碰 ----------
        for path, method in [("/api/files", "GET"),
                             (f"/api/files/read?path={quote('计划.md')}", "GET"),
                             (f"/api/files/download?path={quote('计划.md')}", "GET"),
                             ("/api/files/upload", "POST")]:
            status, _ = call(method, path)
            check(f"未登录访问 {path} → 401", status == 401, f"HTTP {status}")

        # ---------- 列目录 ----------
        status, data = call("GET", "/api/files", token=token)
        names = [e["name"] for e in data.get("entries", [])]
        check("列目录 → 200", status == 200, f"HTTP {status}")
        check("  根目录能看到已有笔记（计划.md）", "计划.md" in names)
        check("  返回结构带 type/size", all(e.get("type") == "file" for e in data["entries"]))

        # ---------- 读文件 ----------
        status, data = call("GET", f"/api/files/read?path={quote('计划.md')}", token=token)
        check("读已有文件 → 200 且有正文", status == 200 and data.get("content", "").strip() != "",
              f"HTTP {status}")

        status, data = call("GET", f"/api/files/read?path={quote('不存在的文件.md')}", token=token)
        check("读不存在的文件 → 400", status == 400, f"HTTP {status} {data.get('detail', '')}")

        status, data = call("GET", f"/api/files/read?path={quote('计划.md')}&max_lines=1", token=token)
        check("max_lines=1 → 截断标记", status == 200 and data.get("truncated") is True
              and data.get("total_lines", 0) > 1)

        # ---------- 下载 ----------
        status, raw = call_raw("GET", f"/api/files/download?path={quote('计划.md')}", token=token)
        check("下载已有文件 → 200 且内容非空", status == 200 and len(raw) > 0, f"HTTP {status}")

        # ---------- 上传 → 读回 → 下载回 ----------
        status, data = upload(token, UPLOAD_NAME, UPLOAD_CONTENT.encode("utf-8"))
        check("上传新文件 → 200", status == 200 and data.get("ok") is True,
              f"HTTP {status} {data if status != 200 else ''}")

        status, data = call("GET", f"/api/files/read?path={quote(UPLOAD_NAME)}", token=token)
        check("读回上传的文件 → 内容一致",
              status == 200 and data.get("content") == UPLOAD_CONTENT,
              f"HTTP {status}")

        status, raw = call_raw("GET", f"/api/files/download?path={quote(UPLOAD_NAME)}", token=token)
        check("下载回上传的文件 → 字节一致", status == 200 and raw.decode("utf-8") == UPLOAD_CONTENT)

        status, data = call("GET", f"/api/files/read?path={quote(UPLOAD_NAME)}&max_lines=2", token=token)
        check("截断读取（3 行只读 2 行）",
              status == 200 and data.get("truncated") is True and data.get("total_lines") == 3)

        status, _ = upload(token, "计划.md", b"x", expect_status=400)
        check("上传同名已有文件 → 400（不覆盖）", status == 400, f"HTTP {status}")

        status, raw = upload(token, "evil.exe", b"MZ", expect_status=400)
        check("上传非法后缀 → 400", status == 400, f"HTTP {status}")

        # ---------- 白名单：路径越界全部拦下 ----------
        for bad in ["../config.py", "notes/../config.py", "../../Windows/win.ini",
                    "..\\config.py", "C:/Windows/win.ini"]:
            status, _ = call("GET", f"/api/files/read?path={quote(bad)}", token=token)
            check(f"路径越界读 {bad} → 400", status == 400, f"HTTP {status}")

        status, _ = call("GET", f"/api/files/download?path={quote('../config.py')}",
                         token=token)
        check("路径越界下载 → 400", status == 400, f"HTTP {status}")

        status, raw = upload(token, "../逃逸.md", b"x", dir="..", expect_status=400)
        check("上传目录越界 → 400", status == 400, f"HTTP {status}")

        status, _ = call("GET", f"/api/files/read?path={quote('notes/xxx.md')}", token=token)
        check("读不存在的文件 → 400", status == 400, f"HTTP {status}")

        # ---------- 假 token ----------
        status, _ = call("GET", "/api/files", token="fake-token")
        check("假 token → 401", status == 401, f"HTTP {status}")
    finally:
        cleanup(token, created_files)

    print(f"\n共 {STATE['pass'] + STATE['fail']} 项，通过 {STATE['pass']}，失败 {STATE['fail']}")
    if STATE["fail"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
