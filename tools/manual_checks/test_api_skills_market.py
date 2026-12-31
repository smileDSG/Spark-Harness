"""技能市场 HTTP 验收：真发请求，把「装 / 卸 / 边界」这条路走一遍。

跟 test_api_skills.py 同一套路：注册测试账号 → 拿 token → 从外面敲 /skills/*。
另外多验一件事：装完之后 /agent 是否真的按这个技能缩窄了工具（纯逻辑层查 tools）。

验收六件事：
    1. 门禁：没登录 / 假 token 访问技能接口 → 401
    2. 清单：默认只有 3 个内置技能，全部 source=builtin
    3. 安装：从本地路径装 examples/skill-packages/daily-digest → 出现在清单里、source=installed
    4. 缩窄：装好的技能在 tools 层只看得见它声明的三个工具
    5. 边界：重复安装、内置技能卸载、越界路径、带脚本的包 → 全部被拒
    6. 卸载：卸载后回到 3 个内置技能，skills/ 目录里不留垃圾

跑完清掉测试账号、token、它产生的会话，以及装上去的技能包。
"""

import io
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / 'src'))

import auth_store
import session_store
import skill_store
import tools

BASE = "http://127.0.0.1:8000"
VERIFY_CODE = "VERIFY-SKILL-MARKET"
USER = "验收技能市场"
PASSWORD = "verify1234"

EXAMPLE = Path(__file__).resolve().parent.parent.parent / "examples" / "skill-packages" / "daily-digest"
SKILL_ID = "daily-digest"
EXPECTED_TOOLS = {"list_files", "read_file", "write_note"}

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



def call(method, path, body=None, token=None, timeout=60):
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


def call_upload(path, filename, blob, token):
    """multipart 上传（只用标准库拼一次，省得为验收引依赖）。"""
    boundary = "----verify-skill-market"
    body = b"".join([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode(),
        b"Content-Type: application/zip\r\n\r\n",
        blob,
        f"\r\n--{boundary}--\r\n".encode(),
    ])
    req = urllib.request.Request(BASE + path, method="POST", data=body)
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            return err.code, json.loads(raw)
        except json.JSONDecodeError:
            return err.code, {"detail": raw}


def zip_bytes(manifest: str, extra: dict | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("SKILL.md", manifest)
        for name, content in (extra or {}).items():
            zf.writestr(name, content)
    return buf.getvalue()


def cleanup(token):
    """删掉测试账号、token、它产生的会话，以及验收期间装上的技能包。"""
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
    if (skill_store.SKILLS_DIR / SKILL_ID).is_dir():
        skill_store.uninstall(SKILL_ID)


def main():
    auth_store.init_db()
    if not auth_store.get_invite(VERIFY_CODE):
        auth_store.create_invite(VERIFY_CODE, 5, "技能市场验收专用")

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
        sys.exit(1)

    try:
        # ---------- 1. 门禁 ----------
        status, _ = call("GET", "/skills", timeout=10)
        check("未登录访问 /skills → 401", status == 401, f"HTTP {status}")

        status, _ = call("POST", "/skills/install", {"path": "E:/x"}, token="fake-token")
        check("假 token 安装 → 401", status == 401, f"HTTP {status}")

        status, _ = call("DELETE", f"/skills/{SKILL_ID}", token="fake-token")
        check("假 token 卸载 → 401", status == 401, f"HTTP {status}")

        # ---------- 2. 初始清单 ----------
        status, data = call("GET", "/skills", token=token, timeout=10)
        skills = data.get("skills", [])
        check("/skills → 200 且默认技能是 general",
              status == 200 and data.get("default") == "general", f"HTTP {status}")
        check("  初始只有 3 个内置技能",
              sorted(s["id"] for s in skills) == ["files", "general", "writing"],
              f"got {[s['id'] for s in skills]}")
        check("  全部标记为内置（source=builtin）",
              all(s.get("source") == "builtin" for s in skills))

        # ---------- 3. 从路径安装 ----------
        status, data = call("POST", "/skills/install", {"path": str(EXAMPLE)}, token=token)
        skill = data.get("skill", {})
        check("从本地路径安装示例技能包 → 200",
              status == 200 and skill.get("id") == SKILL_ID, f"HTTP {status} {data.get('detail', '')}")
        check("  安装结果标记为已安装",
              skill.get("source") == "installed" and skill.get("version") == "1",
              f"{skill.get('source')} v{skill.get('version')}")

        status, data = call("GET", "/skills", token=token, timeout=10)
        ids = [s["id"] for s in data.get("skills", [])]
        check("  清单变成 4 个技能且新的排在最后",
              ids == ["general", "files", "writing", SKILL_ID], f"got {ids}")

        # ---------- 4. 缩窄（纯逻辑层） ----------
        check("is_valid_skill 放行装好的技能", tools.is_valid_skill(SKILL_ID))
        check("技能提示词被带上", "日报整理" in tools.get_skill_prompt(SKILL_ID))
        names = {t["function"]["name"] for t in tools.get_tool_specs(SKILL_ID)}
        check("  技能只看得见它声明的三个工具", names == EXPECTED_TOOLS, f"got {names}")
        check("  写类工具里没声明的一个都看不到",
              not names & {"edit_file", "append_file", "search_files", "glob_files"})

        # ---------- 5. 边界 ----------
        status, data = call("POST", "/skills/install", {"path": str(EXAMPLE)}, token=token)
        check("重复安装同一个技能 → 400", status == 400 and "已经装过" in data.get("detail", ""),
              f"HTTP {status} {data.get('detail', '')}")

        status, data = call("DELETE", "/skills/files", token=token)
        check("卸载内置技能 → 400", status == 400 and "内置技能" in data.get("detail", ""),
              f"HTTP {status} {data.get('detail', '')}")

        status, data = call("POST", "/skills/install", {"path": "no-such-root/x"}, token=token)
        check("安装源不在访问根内 → 400", status == 400, f"HTTP {status} {data.get('detail', '')}")

        manifest = (EXAMPLE / "SKILL.md").read_text(encoding="utf-8")
        evil = manifest.replace(f"id: {SKILL_ID}", "id: evil-skill")
        status, data = call_upload("/skills/install/upload", "evil.zip",
                                   zip_bytes(evil, {"scripts/run.py": "print(1)"}), token)
        check("上传带脚本的技能包 → 400 且说明原因",
              status == 400 and "不允许出现" in data.get("detail", ""),
              f"HTTP {status} {data.get('detail', '')}")

        status, data = call_upload("/skills/install/upload", "notzip.txt", b"hello", token)
        check("上传非 zip → 400", status == 400, f"HTTP {status}")

        # ---------- 6. 上传安装 + 卸载 ----------
        good = manifest.replace(f"id: {SKILL_ID}", "id: zip-skill").replace(
            "name: 日报整理", "name: 压缩包技能")
        status, data = call_upload("/skills/install/upload", "good.zip", zip_bytes(good), token)
        check("上传 zip 技能包安装 → 200",
              status == 200 and data.get("skill", {}).get("id") == "zip-skill",
              f"HTTP {status} {data.get('detail', '')}")

        status, _ = call("DELETE", "/skills/zip-skill", token=token)
        check("卸载上传安装的技能 → 200", status == 200, f"HTTP {status}")

        status, _ = call("DELETE", f"/skills/{SKILL_ID}", token=token)
        check("卸载路径安装的技能 → 200", status == 200, f"HTTP {status}")

        status, data = call("GET", "/skills", token=token, timeout=10)
        check("清单回到 3 个内置技能",
              sorted(s["id"] for s in data.get("skills", [])) == ["files", "general", "writing"],
              f"got {[s['id'] for s in data.get('skills', [])]}")
        check("  技能目录里没留垃圾",
              not any(p.name.startswith((".installing-",)) for p in skill_store.SKILLS_DIR.iterdir())
              if skill_store.SKILLS_DIR.is_dir() else True)

        status, data = call("DELETE", "/skills/never-installed", token=token)
        check("卸载没装过的技能 → 400", status == 400 and "没有装过" in data.get("detail", ""),
              f"HTTP {status} {data.get('detail', '')}")
    finally:
        cleanup(token)

    print(f"\n共 {STATE['pass'] + STATE['fail']} 项，通过 {STATE['pass']}，失败 {STATE['fail']}")
    if STATE["fail"]:
        sys.exit(1)


if __name__ == "__main__":
    main()