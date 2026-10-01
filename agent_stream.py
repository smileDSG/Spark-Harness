"""Agent 的异步流式接口 —— `async for chunk in run_stream(...)`。

这是把同步的 agent_loop.run 桥接成异步生成器的薄壳：
  工作线程跑循环，事件进队列；asyncio 侧逐个取出并 yield。
事件就是 agent_loop emit 出来的那些 dict
（type: status / action / plan / tool_start / tool_result / reflect / delta / ask），
最后一块固定是 {"type": "done", **outcome}——带全量结果（answer / tool_trace / plan…）。

用法（和 demo 框架的 main.py 一个意思）：
    async for chunk in run_stream("你好"):
        if chunk["type"] == "delta":
            print(chunk["text"], end="", flush=True)   # 逐字打字机
        elif chunk["type"] == "tool_start":
            print(f"\\n[调用 {chunk['name']}]", flush=True)

为什么和 main.py 的 /agent/stream 是两份桥接代码：
  那条路服务的是 HTTP SSE（同步生成器逐帧吐给浏览器），
  这条路服务的是 Python 内部的 asyncio 消费者（CLI / 脚本 / 嵌进别的 asyncio 应用）。
  两条路共用同一个 agent_loop 和同一套 emit 事件，没有第二套业务逻辑。

注意：消费者提前 break（不看完）时，工作线程会把这一轮跑完才停——
和 /agent/stream 的"客户端断开但后端照常存档"是同一个取舍。
"""

import asyncio
import queue

import agent_loop
import model_client


async def run_stream(
    user_text, history=None, resume_answer=None, verbose=False, *, session_id="",
    resume_run_id=None, skill=None,
):
    """异步生成器：一边跑 Agent 循环，一边把事件块吐出来。

    参数与 agent_loop.run 完全一致（history / resume_answer / verbose）。
    每一块是一个 dict；正常结束的标志是最后一块 type == "done"，
    出错的标志是 type == "error"（带 message 字段）。
    """
    events: queue.Queue = queue.Queue()

    def worker():
        try:
            outcome = agent_loop.run(
                user_text,
                history=history,
                resume_answer=resume_answer,
                verbose=verbose,
                emit=events.put,          # 每个事件直接进队，顺序天然正确
                session_id=session_id,
                resume_run_id=resume_run_id,
                skill=skill,
            )
            events.put({"type": "done", **outcome})
        except model_client.ModelError as err:
            events.put({"type": "error", "message": str(err)})
        except Exception as exc:          # 兜底：不让线程里的异常凭空消失
            events.put({"type": "error", "message": f"内部错误：{exc}"})
        finally:
            events.put(None)              # 哨兵：生成器见到就收尾

    runner = asyncio.create_task(asyncio.to_thread(worker))

    while True:
        item = await asyncio.to_thread(events.get)   # 阻塞队列 → 异步等待
        if item is None:
            break
        yield item

    await runner           # 等线程收尾（异常已在 error 块里，这里不会炸）


async def _demo():
    """命令行实测：python agent_stream.py [问题]"""
    import sys

    question = sys.argv[1] if len(sys.argv) > 1 else input("You: ")
    print("Agent: ", end="", flush=True)
    shown = False                     # 有没有已经流式打出过正文
    async for chunk in run_stream(question):
        kind = chunk.get("type")
        if kind == "delta":
            print(chunk.get("text", ""), end="", flush=True)
            shown = shown or bool(chunk.get("text"))
        elif kind == "tool_start":
            print(f"\n  [调用 {chunk.get('name')} {chunk.get('args')}]", flush=True)
        elif kind == "tool_result":
            print(f"  [返回] {chunk.get('preview', '')[:60]}", flush=True)
        elif kind == "plan":
            print("\n  [计划] " + " → ".join(chunk.get("steps", [])), flush=True)
        elif kind == "status":
            print(f"\n  [{chunk.get('text', '')}]", flush=True)
        elif kind == "error":
            print(f"\n[出错] {chunk.get('message')}", flush=True)
        elif kind == "done" and not shown:
            # 这轮一个字都没流出来（比如模型没起、或答案是兜底文案）——把完整答案补上
            print(chunk.get("answer", ""), flush=True)
    print()


if __name__ == "__main__":
    asyncio.run(_demo())
