"""运行中事件缓冲 —— 让 SSE 断线后能按 run_id + seq 续传，且不重新执行任务。

对应 docs/obsidian/05-分阶段实施路线.md Wave 5 子项5：
"SSE 通过 run_id + seq 续传，断线不重新执行任务。"

为什么需要它（问题）：
  原来的 /agent/stream 是"一次连接 = 一次执行"：HTTP 连接断了，
  工作线程照常把这一轮跑完并存档，但**事件只推给了那一条断掉的连接**。
  浏览器刷新/断网后前端拿不到任何已产生的事件，只能重新发一次请求
  —— 于是同一个任务被跑第二遍（浪费模型调用，还可能产生副作用）。

怎么做：
  1. 每个 run_id 一个 RunEventBuffer，事件按 seq 递增写入内存；
  2. 断线重连时带 run_id + last_seq，只重放 seq > last_seq 的事件；
  3. 运行结束后缓冲不立刻丢弃（保留 TTL），让"跑完但最后一帧没收到"
     这类情况也能补齐 —— 彻底避免重复执行。

边界（诚实声明）：
  - 缓冲在**进程内存**里。多 worker 部署时，重连必须落到同一进程，
    否则取不到缓冲；跨进程续传需要把缓冲外置（如 SQLite/Redis），本版不做。
  - 超过 TTL 或缓冲被淘汰后，重连会收到 run_not_found，此时只能重新执行。
  - 本模块不参与 Agent 业务逻辑，Agent 侧异常不会因它而中断（写入失败即忽略）。
"""

from __future__ import annotations

import threading
import time
from typing import Any

# 运行结束后缓冲保留多久（秒）。给前端留出"补齐最后一帧"的窗口。
DEFAULT_TTL_SECONDS = 300.0
# 单个 run 最多缓存多少事件，防止长任务把内存吃满。
MAX_EVENTS_PER_RUN = 2000


def _seq_of(event: dict[str, Any]) -> int:
    """取事件的有序序号，兼容 `seq`（SSE 帧）与 `sequence`（RunEvent 信封）。"""
    value = event.get("seq")
    if value is None:
        value = event.get("sequence")
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


class RunEventBuffer:
    """按 run_id 缓存一次运行的事件流，支持按 last_seq 续传。"""

    def __init__(
        self, run_id: str, *, ttl_seconds: float = DEFAULT_TTL_SECONDS, owner: str = ""
    ):
        self.run_id = run_id
        self.owner = owner
        self.ttl_seconds = ttl_seconds
        self._events: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._finished = False
        self._outcome: dict[str, Any] | None = None
        self._updated_at = time.time()

    def append(self, event: dict[str, Any]) -> None:
        """写入一个标准事件（EventSink.to_dict 结构）。失败不影响主流程。"""
        try:
            with self._lock:
                self._events.append(event)
                # 超量时丢最旧的（前端通常只关心尾部），保证内存有界
                if len(self._events) > MAX_EVENTS_PER_RUN:
                    del self._events[: len(self._events) - MAX_EVENTS_PER_RUN]
                self._updated_at = time.time()
        except Exception:
            pass

    def finish(self, outcome: dict[str, Any] | None = None) -> None:
        """标记运行结束并保存最终结果（供断线重连补齐 done 帧）。"""
        with self._lock:
            self._finished = True
            self._outcome = outcome
            self._updated_at = time.time()

    @property
    def finished(self) -> bool:
        return self._finished

    def since(self, last_seq: int = 0) -> list[dict[str, Any]]:
        """返回 seq > last_seq 的事件（按 seq 升序）。last_seq=0 表示从头回放。

        兼容两种字段名：SSE 旧事件用顶层 `seq`（main.py 的 /agent/stream 打的补丁），
        标准 RunEvent 信封用 `sequence`（EventSink 产出）。两者都要能续传。
        """
        with self._lock:
            if last_seq <= 0:
                return list(self._events)
            return [e for e in self._events if _seq_of(e) > last_seq]

    def last_seq(self) -> int:
        with self._lock:
            return _seq_of(self._events[-1]) if self._events else 0

    def outcome(self) -> dict[str, Any] | None:
        with self._lock:
            return self._outcome

    def is_expired(self, now: float | None = None) -> bool:
        if not self._finished:
            return False
        return (now or time.time()) - self._updated_at > self.ttl_seconds


class RunEventBufferRegistry:
    """进程内所有 run 缓冲的注册表（带 TTL 清理）。"""

    def __init__(self, *, ttl_seconds: float = DEFAULT_TTL_SECONDS):
        self.ttl_seconds = ttl_seconds
        self._runs: dict[str, RunEventBuffer] = {}
        self._lock = threading.Lock()

    def get_or_create(self, run_id: str, *, owner: str = "") -> RunEventBuffer:
        with self._lock:
            self._evict_expired_locked()
            buf = self._runs.get(run_id)
            if buf is None:
                buf = RunEventBuffer(
                    run_id, ttl_seconds=self.ttl_seconds, owner=owner
                )
                self._runs[run_id] = buf
            return buf

    def peek(self, run_id: str) -> RunEventBuffer | None:
        """只查不建：用于判断某 run 是否还能续传。"""
        with self._lock:
            self._evict_expired_locked()
            return self._runs.get(run_id)

    def finish(self, run_id: str, outcome: dict[str, Any] | None = None) -> None:
        with self._lock:
            buf = self._runs.get(run_id)
        if buf is not None:
            buf.finish(outcome)

    def _evict_expired_locked(self) -> None:
        expired = [rid for rid, buf in self._runs.items() if buf.is_expired()]
        for rid in expired:
            self._runs.pop(rid, None)


# 进程级默认注册表
_REGISTRY = RunEventBufferRegistry()


def default_registry() -> RunEventBufferRegistry:
    return _REGISTRY
