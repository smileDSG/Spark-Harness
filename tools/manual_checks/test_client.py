"""实测脚本：验证连接器在三种情况下的表现。

运行：python test_client.py
"""

import config
import model_client


def line(title):
    print("\n" + "=" * 46)
    print(title)
    print("=" * 46)


# ---------- 测试1：正常情况 ----------
line("测试1：正常提问")
try:
    r = model_client.ask_model("用一句话介绍你自己")
    print("回答：", r["text"])
    print("耗时：", r["seconds"], "秒 | tokens：", r["tokens"])
except model_client.ModelError as e:
    print("失败：", e)


# ---------- 测试2：模型服务没启动（假装端口错了） ----------
line("测试2：模型服务连不上（模拟服务未启动）")
origin_url = config.MODEL_URL
config.MODEL_URL = "http://127.0.0.1:59999/v1"   # 一个没人监听的端口
try:
    model_client.ask_model("你好")
    print("失败：本该报错却成功了")
except model_client.ModelError as e:
    print("提示信息：", e)
finally:
    config.MODEL_URL = origin_url


# ---------- 测试3：超时 ----------
line("测试3：超时（把超时压到 1 秒，并指向一个不可达地址）")
origin_url = config.MODEL_URL
origin_timeout = config.TIMEOUT
config.MODEL_URL = "http://10.255.255.1/v1"     # 不可达地址，必然拖到超时
config.TIMEOUT = 2
try:
    model_client.ask_model("你好")
    print("失败：本该超时却成功了")
except model_client.ModelError as e:
    print("提示信息：", e)
finally:
    config.MODEL_URL = origin_url
    config.TIMEOUT = origin_timeout

line("测试结束")
