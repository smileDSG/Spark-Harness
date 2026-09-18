"""组件⑦ 账号与邀请码 —— "谁能进这扇门"。

需求里其实藏着两件不同的事，先把它们拆开，后面所有设计都从这条缝里长出来：

    登录 / 注册   —— 证明"你是你自己"     （身份认证 Authentication）
    邀请码        —— 证明"你有资格进来"   （准入控制 Invitation / Allowlist）

第二件比第一件严格：**没有邀请码，连注册这一步都走不完**。
所以邀请码不是注册表单上一个可有可无的装饰字段，它是注册的前置条件——
先验码、再建号、最后把码消耗掉，三个动作在**同一个事务**里完成。
分开做的话，两个人同时拿同一张"只能用一次"的码并发注册，就会双双通过（超发）。

另外还有三组值得单独说的取舍：

1. **密码绝不存明文，也绝不用裸 MD5/SHA256。**
   用 PBKDF2-HMAC-SHA256 + 每个用户独立的随机盐 + 20 万轮迭代。
   裸哈希的问题是"算得太快"：拖库的人拿一张彩虹表、一秒能试上亿次。
   加盐解决的是"两个人密码相同、哈希也相同"（一破全破）；
   加轮数解决的是"试得太快"。这两件事要一起做才成立。

2. **登录成功后发随机 token，服务端存库，可以随时吊销。**
   没用 JWT。JWT 的优点是无状态、不用查库，代价是**发出去就撤不回来**——
   本地应用最需要的恰恰是"退出登录立刻失效"，所以老老实实存库。

3. **账号数据单独一个库文件（AUTH_DB_PATH）。**
   和聊天记录（DB_PATH）分开：一个库损坏或被人删掉，另一个还能用。
   顺带解决本机的老毛病——文件被安全软件锁住时，换个新库名重启即可，
   不用把聊天记录一起丢掉。

本文件只碰数据，不碰 HTTP。对外抛 AuthError（message 直接是给用户看的中文）。
"""

import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

import config

PROJECT_DIR = Path(__file__).parent.resolve()
DB_FILE = (PROJECT_DIR / config.AUTH_DB_PATH).resolve()

# 迭代轮数。调高更安全但登录更慢；20 万轮在本机约 0.05~0.1 秒，人感觉不到
PBKDF2_ROUNDS = 200_000

# 用户名规则：2~20 位，中文/字母/数字/下划线
# 下限取 2 而不是 3：中文名两个字很常见（"小明"），按英文习惯定 3 位会把人挡在门外
USERNAME_RE = re.compile(r"^[\w\u4e00-\u9fa5]{2,20}$")
USERNAME_HINT = "用户名要 2~20 位，只能用中文、字母、数字和下划线"

MIN_PASSWORD_LEN = 6
MAX_PASSWORD_LEN = 64

# token 存库有效期（天）
TOKEN_DAYS = config.TOKEN_DAYS

# 建表只需一次；进程内记住，省掉每个请求都问一遍 sqlite
_inited = False


class AuthError(Exception):
    """账号层统一抛出的错误，message 是给用户看的中文提示。"""


# ---------------------------------------------------------------- 连接与写操作


def _connect():
    """开一次短连接（和组件④一个套路：用完立刻关，规避本机的文件锁）。"""
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(str(DB_FILE), timeout=5)
    except sqlite3.Error as err:
        raise AuthError(f"打不开账号库文件（{DB_FILE.name}）：{err}")
    conn.row_factory = sqlite3.Row
    return conn


def _run_write(sql, params=(), retries=2):
    """写操作：出错自动重试两次（应对偶发的文件锁）。"""
    last_error = None
    for attempt in range(retries + 1):
        conn = _connect()
        try:
            with conn:
                conn.execute(sql, params)
            return
        except sqlite3.OperationalError as err:
            last_error = err
            if "readonly" in str(err).lower() or "locked" in str(err).lower():
                time.sleep(0.2 * (attempt + 1))
                continue
            raise AuthError(f"写入账号库失败：{err}")
        finally:
            conn.close()

    raise AuthError(
        f"写入账号库失败（可能被文件锁拦住）：{last_error}。"
        f"可把 .env 里的 AUTH_DB_PATH 换成一个新文件名后重试。"
    )


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _future(days):
    return (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 建表


def init_db(force=False):
    """建三张表。可以反复调用；进程内只真正执行一次。"""
    global _inited
    if _inited and not force:
        return

    conn = _connect()
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    username      TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    salt          TEXT NOT NULL,
                    invite_code   TEXT,
                    created_at    TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS invite_codes (
                    code       TEXT PRIMARY KEY,
                    note       TEXT,
                    max_uses   INTEGER DEFAULT 1,
                    used_count INTEGER DEFAULT 0,
                    expires_at TEXT,
                    created_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_tokens (
                    token      TEXT PRIMARY KEY,
                    user_id    INTEGER NOT NULL,
                    created_at TEXT,
                    expires_at TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tokens_user ON auth_tokens(user_id)"
            )
    finally:
        conn.close()

    _inited = True


# ---------------------------------------------------------------- 邀请码


def parse_invite_spec(spec):
    """把 .env 里的一行邀请码配置解析成结构。

    格式：CODE:最多可用次数:备注     （后两段可省略）
    例：  SPARK-2026:5:首批内测
          VIP-AB12:1
    """
    parts = [p.strip() for p in str(spec).split(":")]
    code = (parts[0] or "").strip().upper()
    if not code:
        return None
    max_uses = 1
    if len(parts) > 1 and parts[1].isdigit():
        max_uses = max(1, int(parts[1]))
    note = parts[2] if len(parts) > 2 else ""
    return {"code": code, "max_uses": max_uses, "note": note}


def sync_invite_codes(raw=None):
    """把 .env 里配的邀请码"播种"进库，返回新种进去几张。

    **已存在的码一律不覆盖**——这是刻意的：
    如果每次都按 .env 重写 max_uses，那线上那张码被人用掉 3 次之后，
    重启一次程序就"满血复活"了，使用次数上限形同虚设。
    .env 在这里只负责"首次建库时有哪些码"，之后以库为准。
    """
    init_db()
    raw = raw if raw is not None else config.BOOTSTRAP_INVITE_CODES
    specs = [parse_invite_spec(p) for p in str(raw).split(",")]
    specs = [s for s in specs if s]

    added = 0
    conn = _connect()
    try:
        with conn:
            for spec in specs:
                row = conn.execute(
                    "SELECT code FROM invite_codes WHERE code = ?", (spec["code"],)
                ).fetchone()
                if row:
                    continue
                conn.execute(
                    """
                    INSERT INTO invite_codes (code, note, max_uses, used_count, expires_at, created_at)
                    VALUES (?, ?, ?, 0, NULL, ?)
                    """,
                    (spec["code"], spec["note"], spec["max_uses"], _now()),
                )
                added += 1
    finally:
        conn.close()
    return added


def create_invite(code, max_uses=1, note="", days=None):
    """手动新建一张邀请码（给命令行工具用）。days 传入则设过期天数。"""
    init_db()
    code = (code or "").strip().upper()
    if not code:
        raise AuthError("邀请码不能为空")
    if get_invite(code):
        raise AuthError(f"邀请码 {code} 已经存在了")

    expires_at = _future(days) if days else None
    _run_write(
        """
        INSERT INTO invite_codes (code, note, max_uses, used_count, expires_at, created_at)
        VALUES (?, ?, ?, 0, ?, ?)
        """,
        (code, note, max(1, int(max_uses)), expires_at, _now()),
    )
    return get_invite(code)


def get_invite(code):
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM invite_codes WHERE code = ?", ((code or "").strip().upper(),)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def list_invites():
    """列出全部邀请码及其剩余可用次数（管理用）。"""
    init_db()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM invite_codes ORDER BY created_at DESC, code"
        ).fetchall()
    finally:
        conn.close()

    now = _now()
    result = []
    for row in rows:
        item = dict(row)
        remaining = max(0, item["max_uses"] - item["used_count"])
        expired = bool(item["expires_at"]) and item["expires_at"] < now
        if expired:
            status = "expired"
        elif remaining <= 0:
            status = "used_up"
        else:
            status = "active"
        item["remaining"] = remaining
        item["status"] = status
        result.append(item)
    return result


def _assert_invite_usable(conn, code):
    """校验邀请码（在事务内调用）。不通过就抛 AuthError。"""
    row = conn.execute("SELECT * FROM invite_codes WHERE code = ?", (code,)).fetchone()

    # 三种失败给三种文案：用户看到"次数用完"和"码不存在"时该做的事完全不同
    if not row:
        raise AuthError("邀请码不存在，请检查是否输错了（注意中间的连字符）")
    if row["expires_at"] and row["expires_at"] < _now():
        raise AuthError("这张邀请码已经过期了，请向邀请你的人要一张新的")
    if row["used_count"] >= row["max_uses"]:
        raise AuthError("这张邀请码的使用次数已经用完了，请换一张")
    return row


# ---------------------------------------------------------------- 密码


def _hash_password(password, salt):
    """PBKDF2-HMAC-SHA256，返回十六进制字符串。"""
    return hashlib.pbkdf2_hmac(
        "sha256",
        (password or "").encode("utf-8"),
        bytes.fromhex(salt),
        PBKDF2_ROUNDS,
    ).hex()


def _check_username(username):
    if not USERNAME_RE.match(username or ""):
        raise AuthError(USERNAME_HINT)


def _check_password(password):
    password = password or ""
    if len(password) < MIN_PASSWORD_LEN:
        raise AuthError(f"密码至少 {MIN_PASSWORD_LEN} 位，太短容易被猜到")
    if len(password) > MAX_PASSWORD_LEN:
        raise AuthError(f"密码最多 {MAX_PASSWORD_LEN} 位")


# ---------------------------------------------------------------- 用户


def public_user(row):
    """把库里的行转成可以给前端的字段（hash 和 salt 永远不出这层）。"""
    return {
        "id": row["id"],
        "username": row["username"],
        "created_at": row["created_at"],
        "invite_code": row["invite_code"] if "invite_code" in row.keys() else None,
    }


def get_user_by_name(username):
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", ((username or "").strip(),)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def user_count():
    init_db()
    conn = _connect()
    try:
        return conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
    finally:
        conn.close()


def register(username, password, invite_code):
    """注册：验码 → 建号 → 消耗邀请码，三步一个事务。

    返回 {token, user}，注册成功即视为登录（省掉一次多余的登录请求）。

    这里的并发安全靠两层：
      第一层 SELECT 校验，是为了给出**准确的错误文案**（不存在/过期/用完）；
      第二层 UPDATE 带 `used_count < max_uses` 条件，是真正的护栏——
      两个请求可能都在第一层读到 used_count=0，然后一起通过。
      条件更新是原子的，改不到行（rowcount=0）就说明刚被别人抢走了，直接回滚。
    """
    username = (username or "").strip()
    invite_code = (invite_code or "").strip().upper()

    # 先做纯本地校验（不查库），失败得最快，也不占数据库锁
    _check_username(username)
    _check_password(password)
    if not invite_code:
        raise AuthError("请填写邀请码（没有邀请码暂时无法注册）")

    init_db()
    conn = _connect()
    try:
        with conn:            # 进这个块就是一个事务，抛异常自动回滚，不会留半截数据
            _assert_invite_usable(conn, invite_code)

            if conn.execute(
                "SELECT id FROM users WHERE username = ?", (username,)
            ).fetchone():
                raise AuthError("这个用户名已经有人用了，换一个吧")

            salt = secrets.token_hex(16)
            conn.execute(
                """
                INSERT INTO users (username, password_hash, salt, invite_code, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (username, _hash_password(password, salt), salt, invite_code, _now()),
            )
            cur = conn.execute(
                """
                UPDATE invite_codes SET used_count = used_count + 1
                WHERE code = ? AND used_count < max_uses
                """,
                (invite_code,),
            )
            if cur.rowcount != 1:
                raise AuthError("这张邀请码刚好被别人用完了，请换一张")
    except AuthError:
        raise
    except sqlite3.IntegrityError as err:
        # 走到这里基本就是用户名撞车（UNIQUE 约束兜住了并发下的重名）
        if "username" in str(err).lower():
            raise AuthError("这个用户名已经有人用了，换一个吧")
        raise AuthError(f"注册失败：{err}")
    except sqlite3.Error as err:
        raise AuthError(f"注册失败（数据库写入出错）：{err}")
    finally:
        conn.close()

    user = get_user_by_name(username)
    return {"token": issue_token(user["id"]), "user": public_user(user)}


def authenticate(username, password):
    """校验用户名密码，通过返回用户 dict，否则 None。

    注意这里"用户不存在"和"密码错误"返回同一个结果、并且**耗时接近**：
    如果用户不存在就立刻返回，攻击者能靠响应快慢把用户名一个一个试出来。
    所以查不到用户时也照样算一次哈希。
    """
    init_db()
    row = get_user_by_name(username)

    salt = row["salt"] if row else secrets.token_hex(16)
    expected = row["password_hash"] if row else _hash_password("__absent__", salt)
    actual = _hash_password(password or "", salt)

    if not row or not hmac.compare_digest(actual, expected):
        return None
    return row


def login(username, password):
    """登录，返回 {token, user}。"""
    row = authenticate(username, password)
    if not row:
        # 不告诉用户"是用户名错了还是密码错了"——那等于帮攻击者缩小范围
        raise AuthError("用户名或密码不正确")
    return {"token": issue_token(row["id"]), "user": public_user(row)}


# ---------------------------------------------------------------- 登录凭证 token


def issue_token(user_id):
    """发一个新 token 存进库。"""
    token = secrets.token_urlsafe(32)
    _run_write(
        """
        INSERT INTO auth_tokens (token, user_id, created_at, expires_at)
        VALUES (?, ?, ?, ?)
        """,
        (token, user_id, _now(), _future(TOKEN_DAYS)),
    )
    return token


def verify_token(token):
    """用 token 换当前用户。无效/过期返回 None。"""
    token = (token or "").strip()
    if not token:
        return None
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            """
            SELECT u.id, u.username, u.created_at, u.invite_code, t.expires_at AS token_expires
            FROM auth_tokens t JOIN users u ON u.id = t.user_id
            WHERE t.token = ?
            """,
            (token,),
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return None
    if row["token_expires"] and row["token_expires"] < _now():
        # 过期的顺手清掉，免得表只增不减
        revoke_token(token)
        return None
    return public_user(row)


def revoke_token(token):
    """退出登录：把这张 token 从库里删掉，立刻失效。"""
    if not (token or "").strip():
        return False
    init_db()
    _run_write("DELETE FROM auth_tokens WHERE token = ?", (token.strip(),))
    return True


def purge_expired_tokens():
    """清掉所有过期 token，返回清掉的条数。"""
    init_db()
    conn = _connect()
    try:
        with conn:
            cur = conn.execute("DELETE FROM auth_tokens WHERE expires_at < ?", (_now(),))
            return cur.rowcount
    finally:
        conn.close()


# ---------------------------------------------------------------- 命令行自检 / 管理


def _print_invites():
    rows = list_invites()
    if not rows:
        print("（库里还没有邀请码）")
        return
    label = {"active": "可用", "used_up": "已用完", "expired": "已过期"}
    print(f"{'邀请码':<18}{'状态':<8}{'已用/上限':<12}{'备注'}")
    print("-" * 60)
    for r in rows:
        print(
            f"{r['code']:<18}{label[r['status']]:<8}"
            f"{str(r['used_count']) + '/' + str(r['max_uses']):<12}{r['note'] or ''}"
        )


if __name__ == "__main__":
    import sys

    print("账号库文件：", DB_FILE)
    init_db()
    added = sync_invite_codes()

    if len(sys.argv) > 1 and sys.argv[1] == "new":
        # 用法： python auth_store.py new CODE-XXXX 5 备注
        code = sys.argv[2] if len(sys.argv) > 2 else "SPARK-" + secrets.token_hex(2).upper()
        uses = int(sys.argv[3]) if len(sys.argv) > 3 else 1
        note = sys.argv[4] if len(sys.argv) > 4 else "手动创建"
        print("新建邀请码：", create_invite(code, uses, note)["code"])
    else:
        print(f"已建表 ✅（本次新播种 {added} 张邀请码）")

    print()
    print("当前邀请码：")
    _print_invites()
    print()
    print("已注册用户数：", user_count())
    print(f"（token 有效期 {TOKEN_DAYS} 天）")
