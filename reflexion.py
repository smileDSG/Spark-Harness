"""组件④ 的延伸 —— 跨任务的"经验本"（Reflexion）。

先分清两个很像、其实不是一回事的东西：

    Reflection（反思）  —— 在**这一次任务里**回头看一眼：够了吗？错在哪？
                          用完就丢，只影响当前这次回答。代码在 agent_loop._reflect()

    Reflexion（经验本） —— 把这次犯的错、学到的窍门**存下来**，
                          下一次遇到同类任务时先翻一翻，别再摔同一个坑。
                          跨请求、跨会话、重启程序也还在。代码就在本文件。

白话比喻：
    Reflection 是"写完卷子当场检查"，Reflexion 是"错题本"。
    当场检查能让这次考好一点，错题本能让你下次不再错同一道。

存什么（刻意写得很短，因为它是要塞进提示词给小模型看的）：
    goal    —— 当时想干什么（用来判断"这次像不像那次"）
    lesson  —— 一句话教训，比如"路径不要带 notes/ 前缀，直接用 计划.md"
    ok      —— 那次最后是成了还是没成（没成的教训更有价值）

怎么找（文件少，不用向量检索）：
    把本次目标切成两字词，拿去跟历史 goal 做 LIKE 匹配，命中多的排前面。
"""

import sqlite3
import time
from datetime import datetime
from pathlib import Path

import config

PROJECT_DIR = Path(__file__).parent.resolve()
DB_FILE = (PROJECT_DIR / config.DB_PATH).resolve()

MAX_LESSON_CHARS = 120      # 单条教训最长多少字（要塞进提示词，必须短）
MAX_INJECT = 3              # 一次最多往提示词里塞几条


class ReflexionError(Exception):
    """经验本统一抛出的错误。"""


def _connect():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_FILE), timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = _connect()
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reflections (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    goal       TEXT NOT NULL,
                    lesson     TEXT NOT NULL,
                    ok         INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_reflections_goal ON reflections(goal)"
            )
    finally:
        conn.close()


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def save(goal, lesson, ok=True, retries=2):
    """记一条教训。

    失败只打警告、绝不打断主流程 —— 经验本是锦上添花，
    不能让"记笔记"这件事把正事搞砸（和组件⑥ 的旁路原则一个道理）。
    """
    if not config.REFLEXION_ON:
        return False
    if not lesson or not str(lesson).strip():
        return False

    lesson = " ".join(str(lesson).split())[:MAX_LESSON_CHARS]
    goal = " ".join(str(goal or "").split())[:200]

    for attempt in range(retries + 1):
        try:
            init_db()
            conn = _connect()
            try:
                # 同样的教训不重复记 —— 否则同一个坑摔十次，经验本里就十条一样的，
                # 检索时还把其他有用的教训挤掉了。
                dup = conn.execute(
                    "SELECT id FROM reflections WHERE lesson = ? LIMIT 1", (lesson,)
                ).fetchone()
                if dup:
                    return False
                with conn:
                    conn.execute(
                        "INSERT INTO reflections (goal, lesson, ok, created_at) VALUES (?, ?, ?, ?)",
                        (goal, lesson, 1 if ok else 0, _now()),
                    )
            finally:
                conn.close()
            return True
        except sqlite3.Error as err:
            if attempt == retries:
                print(f"[经验本] 写入失败（已忽略）：{err}")
                return False
            time.sleep(0.2 * (attempt + 1))
    return False


def _keywords(text, size=2):
    """把一句话切成两字词的**滑动窗口**（步长 1，不是 2）。

    这里踩过一个坑：一开始用 range(0, n, 2) 跳着切，
    "读一下计划文件" 被切成 ["读一", "下计", "划文"]，正好跳过了关键词"计划"，
    导致明明存过"路径要写 计划.md"这条教训却召回不出来。
    滑动窗口步长必须是 1，重叠没关系，召回率比精确重要。
    """
    cleaned = "".join(ch for ch in str(text) if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")
    if len(cleaned) < size:
        return [cleaned] if cleaned else []
    words = [cleaned[i:i + size] for i in range(0, len(cleaned) - size + 1)]
    # 去重保序：同一个词出现多次，LIKE 命中一次就够了
    return list(dict.fromkeys(words))[:16]


def recall(goal, limit=MAX_INJECT):
    """根据本次目标，翻出最相关的几条历史教训。"""
    if not config.REFLEXION_ON:
        return []

    keywords = _keywords(goal)[:12]
    if not keywords:
        return []

    try:
        init_db()
        conn = _connect()
        try:
            where = " OR ".join(["goal LIKE ?"] * len(keywords))
            rows = conn.execute(
                f"""
                SELECT goal, lesson, ok, created_at,
                       ({" + ".join([f"(goal LIKE ?)" for _ in keywords])}) AS score
                FROM reflections
                WHERE {where}
                ORDER BY score DESC, id DESC
                LIMIT ?
                """,
                (*["%" + k + "%" for k in keywords], *["%" + k + "%" for k in keywords], limit * 3),
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as err:
        print(f"[经验本] 读取失败（已忽略）：{err}")
        return []

    seen = set()
    picked = []
    for row in rows:
        lesson = row["lesson"]
        if lesson in seen:
            continue
        seen.add(lesson)
        picked.append({"goal": row["goal"], "lesson": lesson, "ok": bool(row["ok"])})
        if len(picked) >= limit:
            break
    return picked


def format_for_prompt(lessons):
    """把教训整理成能直接塞进提示词的一段话。"""
    if not lessons:
        return ""
    lines = ["以下是你过去在这类任务上踩过的坑，这次务必避开："]
    for item in lessons:
        flag = "成功经验" if item["ok"] else "失败教训"
        lines.append(f"- [{flag}] {item['lesson']}")
    return "\n".join(lines)


def recent(limit=20):
    """看看最近都记了些什么（调试用）。"""
    try:
        init_db()
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT goal, lesson, ok, created_at FROM reflections ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        finally:
            conn.close()
        return [dict(r) for r in rows]
    except sqlite3.Error:
        return []


def clear():
    """清空经验本（换任务场景时用）。返回清了几条。"""
    try:
        init_db()
        conn = _connect()
        try:
            with conn:
                count = conn.execute("SELECT COUNT(*) FROM reflections").fetchone()[0]
                conn.execute("DELETE FROM reflections")
        finally:
            conn.close()
        return count
    except sqlite3.Error as err:
        print(f"[经验本] 清空失败（已忽略）：{err}")
        return 0


if __name__ == "__main__":
    print("经验本库文件：", DB_FILE)
    init_db()
    save("看看笔记目录有什么", "列目录时 dir 参数留空即可，不要写 notes/ 前缀", ok=True)
    save("读计划.md", "路径要写 计划.md，写成 notes/计划.md 会拼成 notes/notes/ 找不到", ok=False)
    print("\n最近几条：")
    for item in recent(5):
        print(f"  [{'成' if item['ok'] else '败'}] {item['goal'][:20]} → {item['lesson']}")
    print("\n检索「读一下计划文件」能想起：")
    print(format_for_prompt(recall("读一下计划文件")))
