"""组件⑦ 账号与邀请码的测试。

每条用例都对应一个"真的会出事"的地方，不是为了凑覆盖率：

  邀请码   不存在 / 已过期 / 次数用完 / **5 个人抢同一张单次码（超发）**
  注册     用户名重复、用户名不合法、密码太短、失败的注册不该消耗次数
  密码     不明文入库、两个人用同一个密码哈希也不同（盐生效）
  登录     密码对/错、用户不存在
  token    能换到人 / 退出后立刻失效 / 伪造的无效 / 过期的无效

结果同时打印，并写一份到 _auth_test_report.txt（方便在没有终端的场景下查看）。
用临时库跑，不会碰 data/auth.db 里的真实账号。
"""

import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))

import auth_store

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



def expect_error(name, keyword, fn):
    """跑一个应该被拒绝的动作，顺便核对错误文案里有没有关键词。"""
    try:
        fn()
        check(name, False, "居然通过了")
    except auth_store.AuthError as err:
        check(name, keyword in str(err), str(err))
    except Exception as err:  # noqa: BLE001
        check(name, False, f"抛了意外异常 {type(err).__name__}: {err}")


def fresh_db():
    """换一个全新的临时库，保证测试可以反复跑。"""
    tmp = Path(tempfile.mkdtemp(prefix="spark_auth_test_"))
    auth_store.DB_FILE = tmp / "auth.db"
    auth_store._inited = False
    auth_store.init_db()


# pytest 收集不到 main() 的播种/清理流程;autouse fixture 给每个用例挂临时库。
# fixture 必须定义在模块级,pytest 才能在收集阶段发现它。
try:
    import pytest as _pytest
except ImportError:  # 独立运行(python test_auth.py)不依赖 pytest
    _pytest = None

if _pytest is not None:
    @_pytest.fixture(autouse=True, scope="module")
    def _fresh_temp_db():
        # 与 main() 同生命周期:整个模块共用一次全新临时库+播种,
        # 用例之间按文件顺序共享状态(test_seed 先播种,后面的用例消费)。
        fresh_db()
        yield


def raw_query(sql, params=()):
    conn = sqlite3.connect(str(auth_store.DB_FILE))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


# ------------------------------------------------------------------ 用例


def test_seed():
    added = auth_store.sync_invite_codes("TEST-ONE:1:单次,TEST-MANY:3:多次,TEST-DEAD:1:过期")
    check("播种 3 张邀请码", added == 3, f"新增 {added}")

    again = auth_store.sync_invite_codes("TEST-ONE:99:改了次数")
    check("重复播种不覆盖已有码", again == 0, f"新增 {again}")

    one = auth_store.get_invite("TEST-ONE")
    check("已有码的次数上限没被 .env 改写", one["max_uses"] == 1, f"max_uses={one['max_uses']}")

    auth_store._run_write(
        "UPDATE invite_codes SET expires_at = ? WHERE code = ?",
        ("2000-01-01 00:00:00", "TEST-DEAD"),
    )


def test_register_ok():
    result = auth_store.register("小明", "pass1234", "test-one")  # 故意小写，应当自动转大写
    check("用有效邀请码注册成功", bool(result.get("token")) and result["user"]["username"] == "小明")
    check("注册即返回登录 token", len(result["token"]) > 20)

    invite = auth_store.get_invite("TEST-ONE")
    check("注册后邀请码计数 +1", invite["used_count"] == 1, f"used={invite['used_count']}")

    check("用户总数 = 1", auth_store.user_count() == 1)


def test_register_rejections():
    expect_error("邀请码不存在 → 拒绝", "不存在",
                 lambda: auth_store.register("甲甲", "pass1234", "NO-SUCH-CODE"))
    expect_error("邀请码已过期 → 拒绝", "过期",
                 lambda: auth_store.register("乙乙", "pass1234", "TEST-DEAD"))
    expect_error("邀请码已用完 → 拒绝", "用完",
                 lambda: auth_store.register("丙丙", "pass1234", "TEST-ONE"))
    expect_error("邀请码留空 → 拒绝", "邀请码",
                 lambda: auth_store.register("丁丁", "pass1234", ""))
    expect_error("用户名重复 → 拒绝", "已经有人用了",
                 lambda: auth_store.register("小明", "pass1234", "TEST-MANY"))
    expect_error("用户名太短 → 拒绝", "2~20",
                 lambda: auth_store.register("a", "pass1234", "TEST-MANY"))
    expect_error("用户名带空格 → 拒绝", "2~20",
                 lambda: auth_store.register("a b", "pass1234", "TEST-MANY"))
    expect_error("用户名太长（21 位）→ 拒绝", "2~20",
                 lambda: auth_store.register("a" * 21, "pass1234", "TEST-MANY"))
    expect_error("密码太短 → 拒绝", "至少",
                 lambda: auth_store.register("戊戊", "123", "TEST-MANY"))

    check("被拒的注册一个账号都没建出来", auth_store.user_count() == 1,
          f"用户数={auth_store.user_count()}")

    many = auth_store.get_invite("TEST-MANY")
    check("失败的注册不消耗邀请码次数", many["used_count"] == 0,
          f"used={many['used_count']}")


def test_password_storage():
    rows = raw_query("SELECT username, password_hash, salt FROM users")
    row = rows[0]
    check("库里存的不是明文密码", row["password_hash"] != "pass1234")
    check("哈希长度正常（SHA256 十六进制 64 位）", len(row["password_hash"]) == 64,
          f"len={len(row['password_hash'])}")

    # 换个人用完全一样的密码，哈希必须不同（盐生效）
    auth_store.register("小红", "pass1234", "TEST-MANY")
    rows = raw_query("SELECT username, password_hash FROM users")
    hashes = {r["username"]: r["password_hash"] for r in rows}
    check("同样的密码、不同用户 → 哈希不同（加盐生效）",
          hashes["小明"] != hashes["小红"])


def test_login():
    ok = auth_store.login("小明", "pass1234")
    check("正确密码能登录", bool(ok.get("token")))

    expect_error("错误密码 → 拒绝", "不正确", lambda: auth_store.login("小明", "wrongpass"))
    expect_error("不存在的用户 → 拒绝", "不正确",
                 lambda: auth_store.login("查无此人", "pass1234"))
    expect_error("大小写不同的用户名 → 拒绝", "不正确",
                 lambda: auth_store.login("XiaoMing", "pass1234"))


def test_tokens():
    token = auth_store.login("小明", "pass1234")["token"]

    user = auth_store.verify_token(token)
    check("token 能换到当前用户", bool(user) and user["username"] == "小明")

    check("伪造的 token 无效", auth_store.verify_token("fake-token-123") is None)
    check("空 token 无效", auth_store.verify_token("") is None)

    auth_store.revoke_token(token)
    check("退出登录后 token 立刻失效", auth_store.verify_token(token) is None)

    # 过期的 token
    expired = auth_store.issue_token(user["id"])
    auth_store._run_write(
        "UPDATE auth_tokens SET expires_at = ? WHERE token = ?",
        ("2000-01-01 00:00:00", expired),
    )
    check("过期的 token 无效", auth_store.verify_token(expired) is None)
    # 无效的凭证被用到时顺手删掉，免得 token 表只增不减
    leftover = raw_query("SELECT COUNT(*) AS n FROM auth_tokens WHERE token = ?", (expired,))
    check("用到的过期 token 会被顺手回收", leftover[0]["n"] == 0)

    # 再单独造一条过期的（上面那条已经被回收了，测不到批量清理）
    stale = auth_store.issue_token(user["id"])
    auth_store._run_write(
        "UPDATE auth_tokens SET expires_at = ? WHERE token = ?",
        ("2000-01-01 00:00:00", stale),
    )
    left = auth_store.purge_expired_tokens()
    check("能批量清理掉过期 token", left >= 1, f"清理 {left} 条")


def test_concurrent_same_code():
    """5 个人同时抢同一张"只能用一次"的码，只能有 1 个成功。"""
    auth_store.create_invite("CONC-1", 1, "并发测试")
    results = []
    lock = threading.Lock()

    def worker(i):
        try:
            auth_store.register(f"并发用户{i}", "pass1234", "CONC-1")
            outcome = "ok"
        except auth_store.AuthError as err:
            outcome = str(err)
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    success = sum(1 for r in results if r == "ok")
    check("并发抢同一张单次码：恰好 1 个成功（没有超发）", success == 1,
          f"成功 {success} 个 / 共 5 个请求")
    check("没用上的请求都拿到了人话提示",
          all(r == "ok" or "邀请码" in r for r in results))


def test_list_invites():
    rows = {r["code"]: r for r in auth_store.list_invites()}
    check("邀请码列表能看出状态", rows["TEST-DEAD"]["status"] == "expired",
          f"TEST-DEAD={rows['TEST-DEAD']['status']}")
    check("用完的码标成 used_up", rows["TEST-ONE"]["status"] == "used_up",
          f"TEST-ONE={rows['TEST-ONE']['status']}")
    check("剩余的码还有余量时标成 active", rows["TEST-MANY"]["status"] == "active",
          f"TEST-MANY={rows['TEST-MANY']['status']}")
    check("剩余次数算得对（3 张用了 1 张剩 2）", rows["TEST-MANY"]["remaining"] == 2,
          f"remaining={rows['TEST-MANY']['remaining']}")


def main():
    fresh_db()

    test_seed()
    test_register_ok()
    test_register_rejections()
    test_password_storage()
    test_login()
    test_tokens()
    test_concurrent_same_code()
    test_list_invites()

    summary = f"\n结果：{STATE['pass']} 项通过，{STATE['fail']} 项失败"
    REPORT.append(summary)
    print(summary)

    Path(__file__).with_name("_auth_test_report.txt").write_text(
        "\n".join(REPORT), encoding="utf-8"
    )
    return 0 if STATE["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
