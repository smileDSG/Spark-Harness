"""组件③ 的实测脚本：跑够四种场景。

运行：python test_agent.py
"""

import agent_loop


def line(title):
    print("\n" + "#" * 56)
    print("#", title)
    print("#" * 56)


def show(outcome):
    print("\n>>> 最终回答：", outcome["answer"])
    print(
        f">>> {outcome['rounds']} 轮 / {outcome['seconds']} 秒 / "
        f"{outcome['tokens']} tokens / 结束原因：{outcome['stopped_by']}"
    )


# ---------- 场景1：单步就能答 ----------
line("场景1：单步问题（列出有哪些文件）")
show(agent_loop.run("笔记目录里都有哪些文件？"))


# ---------- 场景2：多步（先搜、再读、再答）+ 错误自愈 ----------
line("场景2：多步问题（找内容并总结）")
show(agent_loop.run("帮我找一下读书笔记里关于'参数校验'的记录，用一句话总结"))


# ---------- 场景3：写操作 ----------
line("场景3：写入（让它存一条笔记）")
show(
    agent_loop.run(
        "帮我把这句话存成笔记，标题用「今日结论」：端侧模型的核心价值是隐私和离线可用。"
    )
)


# ---------- 场景4：轮数上限，强制收口 ----------
line("场景4：把最大轮数临时压到 1，看它怎么收口")
origin_max = agent_loop.MAX_ROUNDS
agent_loop.MAX_ROUNDS = 1
show(agent_loop.run("把所有笔记都读一遍，然后总结我整个笔记库的主题"))
agent_loop.MAX_ROUNDS = origin_max


line("测试结束")
