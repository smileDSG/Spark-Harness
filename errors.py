"""组件⑤ 的错误与提示文案中心（Resilience 层）。

为什么要把文案集中到这里：
    文案散落在各个文件里时，改一句话要满项目搜；
    集中之后，用户看到的所有提示都能在这里一眼看完、统一语气。

命名参考行业说法：
    这里的每一类错误对应一种"优雅降级（graceful degradation）"策略。
"""

import config


class AgentError(Exception):
    """带用户可读提示的业务异常基类。"""


class ModelDownError(AgentError):
    """模型服务连不上。"""


class ModelTimeoutError(AgentError):
    """模型响应超时。"""


class BusyError(AgentError):
    """请求太多，排队超时。"""


# ---------- 模型层（组件①会抛这些） ----------

def msg_model_down(model_url=None):
    """返回包含当前模型端点的启动提示，避免端口变更后误导用户。"""
    model_url = model_url or config.MODEL_URL
    return (
        "连不上本地模型服务（当前地址："
        f"{model_url}）。请先双击 E:\\Ollama\\start-spark.bat 启动模型，再重试。"
    )


def msg_model_timeout(seconds):
    return f"模型响应超时（超过 {seconds} 秒），建议调大 .env 里的 TIMEOUT。"


def msg_model_status(code, body):
    return f"模型返回异常状态码 {code}：{body[:200]}"


MSG_MODEL_BAD_FORMAT = "模型返回内容不是合法格式，请查看模型服务日志。"


# ---------- 限流层 ----------

MSG_BUSY = "当前有请求正在处理中，请稍等几秒后重试（本地只有一块显卡，一次只能处理一个请求）。"
MSG_QUEUE_TIMEOUT = "排队等待超过 {seconds} 秒仍未轮到，请稍后重试。"


# ---------- 预算层 ----------

MSG_TIME_BUDGET = "这次处理已经超过 {seconds} 秒上限，我先把手头查到的信息给你，剩下的可以再问一次。"
MSG_TOKEN_BUDGET = "这次处理消耗的 token 已达上限（{tokens}），我先停下来，避免继续消耗。"


# ---------- 兜底 ----------

MSG_INTERNAL = "服务内部出错了，已记录日志（详见 trace）。可以稍后重试，或查看服务端输出。"


# ---------- 账号层（组件⑦） ----------

MSG_NEED_LOGIN = "请先登录。这个功能只对持邀请码注册的账号开放。"
MSG_TOKEN_EXPIRED = "登录状态已失效（可能是过期或已在别处退出），请重新登录。"
MSG_BAD_AUTH_HEADER = "登录凭证格式不对，应为 Authorization: Bearer <token>。"


def short_error(exc, limit=200):
    """把任意异常压成一行短描述，方便放进返回里。"""
    text = f"{type(exc).__name__}: {exc}"
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


# ---------- M00：结构化错误（新模块统一用这个，旧类型保持不动） ----------
#
# 约定（见 docs/plans/2026-09-18-harness-modular-blueprint.md M00）：
#   错误至少包含 code / message / retryable / evidence 四要素，可 JSON 序列化，
#   方便 trace 记录、SSE 回推、UI 判断"能不能重试"。


class HarnessError(Exception):
    """带结构化信息的能力错误：不仅有人能读的话，还有机器能判的字段。

    字段：
      code      稳定错误码（如 'tool.boundary'），前端/断言用它判断，不匹配界面文案；
      message   给人看的说明（可含多语言/换行）；
      retryable 是否值得原样重试（False 表示重试大概率还是同样失败）；
      evidence  定位证据（路径、行号、预览等），可空列表；
    """

    def __init__(self, code, message="", retryable=False, evidence=None):
        super().__init__(message or code)
        self.code = str(code)
        self.message = message or self.code
        self.retryable = bool(retryable)
        self.evidence = list(evidence or [])

    def to_dict(self):
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "evidence": list(self.evidence),
        }

    def to_json(self):
        import json
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)
