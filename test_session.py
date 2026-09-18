"""组件④ 的实测脚本：验证"记性"到底管不管用。

重点看第二轮：用户说的是"把它存成笔记"，"它"指第一轮读到的内容。
如果记忆没生效，第二轮模型根本不知道"它"是什么。

运行：python test_session.py
"""

import agent_loop
import session_store


def line(title):
    print("\n" + "#" * 56)
    print("#", title)
    print("#" * 56)


def ask(session_id, text, show_history=False):
    """模拟一次带记忆的提问。"""
    history = session_store.load_history(session_id)
    if show_history:
        print(">>> 回放给模型的历史：")
        for msg in history:
            print(f"    [{msg['role']}] {msg['content'][:60]}")
        if not history:
            print("    （空，这是第一轮）")

    outcome = agent_loop.run(text, history=history, verbose=False)
    session_store.save_turn(session_id, text, outcome)

    print(f"\n>>> 提问：{text}")
    print(f">>> 回答：{outcome['answer']}")
    print(f">>> {outcome['rounds']} 轮 / {outcome['seconds']} 秒 / 结束原因：{outcome['stopped_by']}")
    return outcome


session_store.init_db()
sid = session_store.create_session("多轮对话测试")
print("会话编号：", sid)


# ---------- 第一轮：读一份笔记 ----------
line("第 1 轮：让它读一份笔记")
ask(sid, "帮我看看 计划.md 里都写了什么", show_history=True)


# ---------- 第二轮：用"它"指代第一轮的内容 ----------
line("第 2 轮：用「把它…」指代上一轮内容（关键测试）")
ask(sid, "把刚才那份笔记的内容存成一条新笔记，标题叫「计划备份」", show_history=True)


# ---------- 第三轮：延续上下文 ----------
line("第 3 轮：接着上文继续问")
ask(sid, "我刚才让你存的那条笔记，标题是什么？", show_history=True)


# ---------- 看库里存了什么 ----------
line("存档检查：这个会话里存了哪些消息")
for msg in session_store.get_messages(sid):
    print(f"  [{msg['role']:9}] {msg['content'][:70]}")


line("当前所有会话")
for s in session_store.list_sessions(5):
    print(f"  {s['id']}  {s['title']}  {s['msg_count']} 条消息  最后活跃 {s['updated_at']}")
