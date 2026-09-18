"""组件⑤ 的实测脚本：把四种意外各造一遍，看它兜不兜得住。

运行：python test_resilience.py
"""

import time

import agent_loop
import config
import errors
import model_client


def line(title):
    print("\n" + "#" * 56)
    print("#", title)
    print("#" * 56)


# ---------- 1. 模型服务连不上 ----------
line("1. 模型服务连不上（把地址指向一个没人监听的端口）")
origin_url = config.MODEL_URL
config.MODEL_URL = "http://127.0.0.1:59999/v1"
try:
    agent_loop.run("你好")
    print("失败：本该报错")
except model_client.ModelError as err:
    print("提示给用户的内容：", err)
finally:
    config.MODEL_URL = origin_url


# ---------- 2. 超时（只重试一次） ----------
line("2. 超时：指向不可达地址，看它重不重试、等多久")
origin_url = config.MODEL_URL
origin_timeout = config.TIMEOUT
config.MODEL_URL = "http://10.255.255.1/v1"
config.TIMEOUT = 2
start = time.time()
try:
    agent_loop.run("你好")
    print("失败：本该超时")
except model_client.ModelError as err:
    cost = time.time() - start
    print(f"提示给用户的内容：{err}")
    print(f"总耗时 {cost:.1f} 秒（约等于 2 秒超时 × 重试 1 次 + 收尾，说明确实只重试了一次）")
finally:
    config.MODEL_URL = origin_url
    config.TIMEOUT = origin_timeout


# ---------- 3. 时间预算：故意把上限压到 2 秒 ----------
line("3. 时间预算：把单次请求上限压到 2 秒，跑一个多步任务")
origin_max = config.MAX_SECONDS
config.MAX_SECONDS = 2
outcome = agent_loop.run("把计划.md 和读书笔记.md 都读一遍，然后比较一下两者的主题")
print("结束原因：", outcome["stopped_by"])
print("回答：", outcome["answer"][:300])
config.MAX_SECONDS = origin_max


# ---------- 4. token 预算：压到很小 ----------
line("4. token 预算：把上限压到 500，看它何时停")
origin_tokens = config.MAX_TOKENS_BUDGET
config.MAX_TOKENS_BUDGET = 500
outcome = agent_loop.run("把所有笔记都读一遍并总结")
print("结束原因：", outcome["stopped_by"])
print("回答：", outcome["answer"][:200])
config.MAX_TOKENS_BUDGET = origin_tokens


# ---------- 5. 配置自检 ----------
line("5. 当前预算配置")
config.show()

line("测试结束")
