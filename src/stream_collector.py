"""流式拼装器 —— 把模型的增量碎片拼回一个完整的响应。

为什么需要它：
  流式模式下模型不会一次给完整消息：正文是一个个字蹦的，工具调用更碎——
  id/名字先到，arguments 的 JSON 被切成几十片分批来。
  打字机显示不需要完整结果，但下游业务（存历史、数 token、执行工具）需要。
  StreamCollector 边收边攒，流结束时 build() 吐出与非流式等价的完整结构。

刻意避开的一个坑：
  常见错误写法是"新工具调用用 len(tool_calls) 当下标、追加用 max(keys)"。
  模型**并行调两个工具**时，两个调用的参数分片会交替到达，那样拼一定串味。
  OpenAI 协议里每个分片自带 index 字段，就是为并行调用设计的——
  这里直接拿 index 当 key，谁的分片归谁，怎么交错都不会拼错。

用法：
    collector = StreamCollector()
    for 块 in 流:
        collector.feed(StreamChunk(delta_content=块文本))
    result = collector.build()
    # {"content": "完整正文", "tool_calls": [...], "usage": {...}, "finish_reason": "stop"}
"""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class StreamChunk:
    """一个流式增量块。字段全给默认值，按需填——没有的字段就不传。"""

    delta_content: str = ""                  # 正文增量（一个或几个字）
    tool_call_index: Optional[int] = None    # 工具调用序号（并行调用时区分是哪一个）
    tool_call_id: str = ""                   # 工具调用 id（通常只在第一个分片出现）
    tool_call_name: str = ""                 # 工具名（可能分片，要做累积）
    delta_tool_call_args: str = ""           # 工具参数的 JSON 增量片段
    usage: Optional[dict] = None             # token 统计（通常只在最后一帧出现）
    finish_reason: str = ""                  # 结束原因（stop / tool_calls / length）


@dataclass
class StreamCollector:
    """收集流式响应，拼接完整的响应结构。

    content / tool_calls / usage / finish_reason 全程累积，
    build() 出来的就是"假如不走流式，模型本来会一次给全的那份东西"。
    """

    content: str = ""
    tool_calls: dict = field(default_factory=dict)   # index -> {"id","type","function":{...}}
    usage: dict = field(default_factory=dict)
    finish_reason: str = ""

    def feed(self, chunk: StreamChunk) -> None:
        """喂入一个流式块。脏块/空块直接忽略，不让一条坏帧拖垮整个流。"""
        if chunk.delta_content:
            self.content += chunk.delta_content

        # index 为 None 表示这个块不带工具调用信息（纯正文/usage 帧）
        if chunk.tool_call_index is not None:
            slot = self.tool_calls.setdefault(chunk.tool_call_index, {
                "id": "", "type": "function",
                "function": {"name": "", "arguments": ""},
            })
            if chunk.tool_call_id:
                slot["id"] = chunk.tool_call_id
            if chunk.tool_call_name:
                # 名字也可能被切成几片，必须累积而不是只在第一片取
                slot["function"]["name"] += chunk.tool_call_name
            if chunk.delta_tool_call_args:
                slot["function"]["arguments"] += chunk.delta_tool_call_args

        if chunk.usage:
            self.usage.update(chunk.usage)
        if chunk.finish_reason:
            self.finish_reason = chunk.finish_reason

    @property
    def is_empty(self) -> bool:
        """一个字、一个工具调用都没收到（用来判断断流时是"半截"还是"全无"）。"""
        return not self.content and not self.tool_calls

    def build(self) -> dict:
        """构建完整响应（OpenAI message 形状，和非流式解包直接对上）。"""
        tool_calls = [
            {
                "id": slot["id"] or f"call_{idx}",
                "type": slot["type"],
                "function": slot["function"],
            }
            for idx, slot in sorted(self.tool_calls.items())
        ]
        return {
            "content": self.content,
            "tool_calls": tool_calls,
            "usage": self.usage,
            "finish_reason": self.finish_reason,
        }
