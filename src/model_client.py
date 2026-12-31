"""组件① 模型连接器 —— 整个项目里唯一跟模型说话的地方。

守则（很重要）：
  1. 只做翻译和转接，不做任何业务判断（比如"要不要调工具"不归它管）
  2. 对外只给业务代码一个函数：ask_model(...)
  3. 出错时抛中文提示，让调用方知道下一步该干什么
"""

import json
import time

import requests

import config
import errors
from stream_collector import StreamChunk, StreamCollector


class ModelError(Exception):
    """连接器统一抛出的错误。message 是给人看的中文提示。"""


# ---------- 块1：打包请求（把中文问题翻译成模型认识的格式） ----------


def _build_body(messages, model_name, tools=None):
    body = {
        "model": model_name,
        "messages": messages,
        "temperature": config.TEMPERATURE,
        "top_p": config.TOP_P,
        "max_tokens": config.MAX_TOKENS,
        # 这个参数控制"思考模式"：false = 直接回答，响应更快
        "chat_template_kwargs": {"enable_thinking": config.ENABLE_THINKING},
    }
    if tools:
        # 工具清单只是"顺便捎上"，连接器不关心里面是什么内容
        body["tools"] = tools
    return body


# ---------- 块2：发送（唯一出现模型地址的一行在这里） ----------


def _post(body, allow_retry=True, base_url=None):
    """真正发请求的地方：整个项目里唯一出现模型地址的一行在这里。

    兜底策略（组件⑤）：
      - 连不上 → 不重试（服务没启动，重试也是白费），直接给明确提示
      - 超时   → 重试一次（可能是偶发卡顿）

    base_url：可选的模型地址覆盖（专家可指定不同端点）。缺省用 config.MODEL_URL。
    """
    endpoint = (base_url or config.MODEL_URL) + "/chat/completions"
    try:
        resp = requests.post(
            endpoint,
            json=body,
            timeout=config.TIMEOUT,
        )
    except requests.exceptions.ConnectionError:
        # 最常见的坑：模型服务没启动
        raise ModelError(errors.msg_model_down(base_url))
    except requests.exceptions.Timeout:
        if allow_retry:
            return _post(body, allow_retry=False, base_url=base_url)   # 超时重试一次
        raise ModelError(errors.msg_model_timeout(config.TIMEOUT))

    if resp.status_code != 200:
        raise ModelError(errors.msg_model_status(resp.status_code, resp.text))

    try:
        return resp.json()
    except ValueError:
        raise ModelError(errors.MSG_MODEL_BAD_FORMAT)


def _strip_stream(body):
    """退化重发前把流式专用参数摘掉，否则服务端可能连非流式也一起拒。"""
    clean = dict(body)
    clean.pop("stream", None)
    clean.pop("stream_options", None)
    return clean


def _post_stream(body, on_delta, base_url=None):
    """流式请求：边收边吐给 on_delta，最后拼回与 _post 相同的结构。

    为什么要拼回同样的结构：下游（agent_loop）只认一种解包方式，
    流式与否不该让它操心（细节收口在这一处，和 _post 是同一个思路）。

    兜底：
      - 服务不支持 stream（4xx）→ 退化成非流式重发一次，功能不丢
      - 收到一半断流 → 已拿到的部分照常用（有一半也比全没有强）

    base_url：可选的模型地址覆盖（专家可指定不同端点）。缺省用 config.MODEL_URL。
    """
    endpoint = (base_url or config.MODEL_URL) + "/chat/completions"
    stream_started = time.perf_counter()
    first_token_at = None

    try:
        resp = requests.post(
            endpoint,
            json=body,
            timeout=config.TIMEOUT,
            stream=True,
        )
    except requests.exceptions.ConnectionError:
        raise ModelError(errors.msg_model_down(base_url))

    if resp.status_code != 200:
        return _post(_strip_stream(body), base_url=base_url)

    collector = StreamCollector()

    try:
        # llama.cpp 的 SSE 响应是 UTF-8，但 Content-Type 可能没有 charset。
        # requests 此时会按 ISO-8859-1 自动解码，中文正文和工具参数都会变成
        # mojibake（例如“计划.md”变成“è®¡å...”）。始终先取原始 bytes，
        # 再在协议边界显式按 UTF-8 解码。
        for line in resp.iter_lines(decode_unicode=False):
            if isinstance(line, bytes):
                line = line.decode("utf-8", errors="replace")
            line = (line or "").strip()
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue                          # 空行 / 保活注释行
            payload = line[len("data:"):].strip()
            if payload == "[DONE]":
                break
            try:
                chunk = json.loads(payload)
            except ValueError:
                continue                          # 脏帧跳过，流式容错优先

            choices = chunk.get("choices") or []
            if not choices:
                # 末尾的 usage 帧没有 choices，只有统计——喂给拼装器记账
                if chunk.get("usage"):
                    collector.feed(StreamChunk(usage=chunk["usage"]))
                continue
            delta = choices[0].get("delta") or {}

            text = delta.get("content")
            if text:
                if first_token_at is None:
                    first_token_at = time.perf_counter()
                if on_delta:
                    try:
                        on_delta(text)
                    except Exception:
                        on_delta = None           # 回调坏了不能拖垮推理本身

            # 正文帧与每个工具调用分片各喂一次（分片带 index，拼装器负责归位）
            collector.feed(StreamChunk(
                delta_content=text or "",
                finish_reason=choices[0].get("finish_reason") or "",
            ))
            for frag in delta.get("tool_calls") or []:
                fn = frag.get("function") or {}
                if first_token_at is None and (
                    frag.get("id") or fn.get("name") or fn.get("arguments")
                ):
                    first_token_at = time.perf_counter()
                collector.feed(StreamChunk(
                    tool_call_index=frag.get("index", 0),
                    tool_call_id=frag.get("id") or "",
                    tool_call_name=fn.get("name") or "",
                    delta_tool_call_args=fn.get("arguments") or "",
                ))

    except (requests.exceptions.ChunkedEncodingError, requests.exceptions.ConnectionError,
            requests.exceptions.Timeout):
        # 断流：一个字都没拿到才算失败，否则用已收到的部分兜底
        if collector.is_empty:
            raise ModelError(errors.msg_model_timeout(config.TIMEOUT))

    result = collector.build()
    message = {"content": result["content"], "tool_calls": result["tool_calls"]}
    return {
        "choices": [{"message": message}],
        "usage": result["usage"],
        "_ttft_seconds": (
            round(max(0.0, first_token_at - stream_started), 6)
            if first_token_at is not None else None
        ),
    }


# ---------- 块3：解包 + 块4：对外统一入口 ----------


def chat(messages, tools=None, model_name=None, model_url=None, on_delta=None):
    """给一整条"消息账本"，拿回模型这一轮的动作。

    messages 是账本（系统提示、用户问题、模型回答、工具结果……），
    tools 是工具说明书清单（可以为空）。

    model_name / model_url：可选的模型档位覆盖（专家可指定不同模型 / 端点）。
    任一为 None 时回落全局 config（MODEL_NAME / MODEL_URL）。

    on_delta：可选的逐字回调。传了就走流式（stream=true），
    模型每吐一段正文就调一次 on_delta(片段)；不传则保持原来的非流式。
    两种模式的返回结构完全一致，调用方无感知。

    返回统一结构：
        {"text": "...", "tool_calls": [...], "tokens": 128,
         "prompt_tokens": 96, "completion_tokens": 32,
         "seconds": 1.3, "ttft_seconds": 0.4}
    """
    started = time.perf_counter()
    body = _build_body(messages, model_name or config.MODEL_NAME, tools=tools)
    if on_delta is not None:
        body["stream"] = True
        # 让服务端在流结束前额外推一帧 usage，不然流式拿不到 token 数
        body["stream_options"] = {"include_usage": True}
        raw = _post_stream(body, on_delta, base_url=model_url)
    else:
        raw = _post(body, base_url=model_url)

    choices = raw.get("choices") or [{}]
    message = choices[0].get("message") or {}
    usage = raw.get("usage") or {}

    answer = (message.get("content") or "").strip()
    if not answer:
        # 思考模式开着时，正文可能在 reasoning_content 里；这里兜底取一次
        answer = (message.get("reasoning_content") or "").strip()

    return {
        "text": answer,
        "tool_calls": message.get("tool_calls") or [],  # 原样交出去，组件③负责处理
        "tokens": usage.get("total_tokens"),
        # 透出 provider usage，供 tokenizer 估算校准；缺失时保持 None，兼容旧服务。
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "total_tokens": usage.get("total_tokens"),
        "seconds": round(time.perf_counter() - started, 2),
        "ttft_seconds": raw.get("_ttft_seconds"),
    }


def ask_model(text, model_name=None, model_url=None, on_delta=None):
    """最简单的用法（业务层常用）：给一句话，拿回统一结构。"""
    return chat([{"role": "user", "content": text}], model_name=model_name, model_url=model_url, on_delta=on_delta)


if __name__ == "__main__":
    # 命令行直接实测：python model_client.py
    result = ask_model("用一句话介绍你自己")
    print("回答：", result["text"])
    print("耗时：", result["seconds"], "秒")
    print("tokens：", result["tokens"])
