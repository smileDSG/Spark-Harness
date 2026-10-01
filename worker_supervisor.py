"""单进程 worker supervisor：有界排队、任务状态和安全的排队取消。"""

from __future__ import annotations

import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

import checkpoint_store


class SupervisorError(Exception):
    """worker supervisor 的统一异常。"""


class SupervisorQueueFull(SupervisorError):
    """任务队列在等待窗口内没有空位。"""


class SupervisorJobNotFound(SupervisorError):
    """找不到指定任务。"""


class SupervisorJobCancelled(SupervisorError):
    """任务在执行前被取消。"""


class WorkerHandlerNotFound(SupervisorError):
    """持久化任务没有对应的 kind/version handler。"""


class WorkerHandlerConflict(SupervisorError):
    """同一个 kind/version 已经注册了另一个 handler。"""


@dataclass(frozen=True)
class WorkerHandlerSpec:
    kind: str
    payload_version: int
    handler: Callable[[dict[str, Any]], Any]


class WorkerHandlerRegistry:
    """持久化 job 的稳定路由表；只保存进程内 callable，不写入数据库。"""

    def __init__(self):
        self._handlers: dict[tuple[str, int], WorkerHandlerSpec] = {}
        self._lock = threading.RLock()

    def register(
        self,
        kind: str,
        handler: Callable[[dict[str, Any]], Any],
        *,
        payload_version: int = 1,
        replace: bool = False,
    ) -> WorkerHandlerSpec:
        if not kind or not kind.strip():
            raise ValueError("handler kind 不能为空")
        if not callable(handler):
            raise TypeError("handler 必须可调用")
        if payload_version < 1:
            raise ValueError("payload_version 必须 >= 1")
        key = (kind, payload_version)
        spec = WorkerHandlerSpec(kind, payload_version, handler)
        with self._lock:
            if key in self._handlers and not replace:
                raise WorkerHandlerConflict(
                    f"handler {kind}@v{payload_version} 已经注册"
                )
            self._handlers[key] = spec
        return spec

    def resolve(self, kind: str, *, payload_version: int = 1) -> WorkerHandlerSpec:
        with self._lock:
            spec = self._handlers.get((kind, payload_version))
        if spec is None:
            raise WorkerHandlerNotFound(
                f"没有注册 handler {kind}@v{payload_version}"
            )
        return spec

    def dispatch(self, job: dict[str, Any]) -> Any:
        spec = self.resolve(
            job.get("kind", ""),
            payload_version=int(job.get("payload_version") or 1),
        )
        return spec.handler(job)

    def describe(self) -> list[dict[str, Any]]:
        with self._lock:
            specs = list(self._handlers.values())
        return [
            {"kind": spec.kind, "payload_version": spec.payload_version}
            for spec in sorted(specs, key=lambda item: (item.kind, item.payload_version))
        ]


class RetryableWorkerError(SupervisorError):
    """handler 明确声明本次失败可安全重试。"""


@dataclass
class _Job:
    job_id: str
    fn: Callable[[], Any]
    submitted_at: float = field(default_factory=time.monotonic)
    status: str = "queued"
    cancel_requested: bool = False
    started_at: float | None = None
    finished_at: float | None = None
    result: Any = None
    error: BaseException | None = None
    done: threading.Event = field(default_factory=threading.Event)


class JobHandle:
    """提交后的轻量句柄，不暴露内部线程和队列。"""

    def __init__(self, supervisor: "WorkerSupervisor", job_id: str):
        self._supervisor = supervisor
        self.job_id = job_id

    def wait(self, timeout: float | None = None) -> Any:
        return self._supervisor.wait(self.job_id, timeout=timeout)

    def cancel(self) -> dict[str, Any]:
        return self._supervisor.cancel(self.job_id)

    def snapshot(self) -> dict[str, Any]:
        return self._supervisor.snapshot(self.job_id)


class WorkerSupervisor:
    """管理有限数量的本地 worker，不替代 durable checkpoint。"""

    def __init__(
        self,
        *,
        max_workers: int = 1,
        max_queue: int = 1,
        thread_name: str = "agent-worker",
    ):
        if max_workers < 1:
            raise ValueError("max_workers 必须 >= 1")
        if max_queue < 1:
            raise ValueError("max_queue 必须 >= 1")
        self.max_workers = max_workers
        self.max_queue = max_queue
        self._queue: queue.Queue[_Job | None] = queue.Queue(maxsize=max_queue)
        self._records: dict[str, _Job] = {}
        self._lock = threading.RLock()
        self._worker_context = threading.local()
        self._shutdown = False
        self._workers = [
            threading.Thread(
                target=self._worker_loop,
                name=f"{thread_name}-{index}",
                daemon=True,
            )
            for index in range(max_workers)
        ]
        for worker in self._workers:
            worker.start()

    def submit(
        self,
        fn: Callable[[], Any],
        *,
        job_id: str | None = None,
        timeout: float | None = None,
    ) -> JobHandle:
        if not callable(fn):
            raise TypeError("fn 必须可调用")
        record = _Job(job_id or "j" + uuid.uuid4().hex, fn)
        with self._lock:
            if self._shutdown:
                raise SupervisorError("worker supervisor 已关闭")
            if record.job_id in self._records:
                raise SupervisorError(f"任务 {record.job_id} 已存在")
            self._records[record.job_id] = record
        try:
            self._queue.put(record, timeout=timeout)
        except queue.Full as err:
            with self._lock:
                self._records.pop(record.job_id, None)
            raise SupervisorQueueFull("任务队列已满") from err
        return JobHandle(self, record.job_id)

    def wait(self, job_id: str, *, timeout: float | None = None) -> Any:
        record = self._get(job_id)
        if not record.done.wait(timeout):
            raise TimeoutError(f"等待任务 {job_id} 超时")
        with self._lock:
            status = record.status
            error = record.error
            result = record.result
        if status == "cancelled":
            raise SupervisorJobCancelled(f"任务 {job_id} 已取消")
        if status == "failed" and error is not None:
            raise error
        return result

    def cancel(self, job_id: str) -> dict[str, Any]:
        record = self._get(job_id)
        with self._lock:
            record.cancel_requested = True
            if record.status == "queued":
                record.status = "cancelled"
                record.finished_at = time.monotonic()
                record.done.set()
            return self._snapshot(record)

    def snapshot(self, job_id: str) -> dict[str, Any]:
        return self._snapshot(self._get(job_id))

    def current_job_metrics(self) -> dict[str, Any]:
        """返回当前 worker 任务的低基数运行指标；非 worker 线程返回空字典。"""
        return dict(getattr(self._worker_context, "metrics", {}))

    def shutdown(self, *, wait: bool = True) -> None:
        with self._lock:
            if self._shutdown:
                return
            self._shutdown = True
        if wait:
            self._queue.join()
        else:
            self._cancel_queued()
        for _ in self._workers:
            self._queue.put(None)
        if wait:
            for worker in self._workers:
                worker.join(timeout=5)

    def _get(self, job_id: str) -> _Job:
        with self._lock:
            record = self._records.get(job_id)
        if record is None:
            raise SupervisorJobNotFound(f"任务 {job_id} 不存在")
        return record

    def _snapshot(self, record: _Job) -> dict[str, Any]:
        with self._lock:
            queue_wait_seconds = None
            if record.started_at is not None:
                queue_wait_seconds = round(
                    max(0.0, record.started_at - record.submitted_at), 6
                )
            return {
                "job_id": record.job_id,
                "status": record.status,
                "cancel_requested": record.cancel_requested,
                "submitted_at": record.submitted_at,
                "started_at": record.started_at,
                "finished_at": record.finished_at,
                "queue_wait_seconds": queue_wait_seconds,
            }

    def _cancel_queued(self) -> None:
        while True:
            try:
                record = self._queue.get_nowait()
            except queue.Empty:
                return
            if record is not None:
                with self._lock:
                    record.cancel_requested = True
                    record.status = "cancelled"
                    record.finished_at = time.monotonic()
                    record.done.set()
            self._queue.task_done()

    def _worker_loop(self) -> None:
        while True:
            record = self._queue.get()
            if record is None:
                self._queue.task_done()
                return
            with self._lock:
                if record.status == "cancelled":
                    record.done.set()
                    self._queue.task_done()
                    continue
                record.status = "running"
                record.started_at = time.monotonic()
                self._worker_context.metrics = {
                    "job_id": record.job_id,
                    "queue_wait_seconds": round(
                        max(0.0, record.started_at - record.submitted_at), 6
                    ),
                }
            try:
                result = record.fn()
            except BaseException as err:
                with self._lock:
                    record.error = err
                    record.status = "failed"
            else:
                with self._lock:
                    record.result = result
                    record.status = "completed"
            finally:
                with self._lock:
                    record.finished_at = time.monotonic()
                    record.done.set()
                try:
                    del self._worker_context.metrics
                except AttributeError:
                    pass
                self._queue.task_done()


class PersistentJobHandle:
    """持久化任务句柄；进程重启后仍可通过 job_id 查询。"""

    def __init__(self, job_id: str):
        self.job_id = job_id

    def snapshot(self) -> dict[str, Any]:
        job = checkpoint_store.load_worker_job(self.job_id)
        if job is None:
            raise SupervisorJobNotFound(f"任务 {self.job_id} 不存在")
        return job

    def cancel(self) -> dict[str, Any]:
        job = checkpoint_store.cancel_worker_job(self.job_id)
        if job is None:
            raise SupervisorJobNotFound(f"任务 {self.job_id} 不存在")
        return job

    def wait(self, timeout: float | None = None) -> Any:
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            job = self.snapshot()
            if job["status"] == "completed":
                return job["result"]
            if job["status"] == "cancelled":
                raise SupervisorJobCancelled(f"任务 {self.job_id} 已取消")
            if job["status"] == "failed":
                raise SupervisorError(job["error"] or f"任务 {self.job_id} 执行失败")
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError(f"等待任务 {self.job_id} 超时")
            time.sleep(0.02)


class PersistentWorkerSupervisor:
    """基于 SQLite worker_jobs 的可恢复 supervisor。"""

    def __init__(
        self,
        handler: Callable[[dict[str, Any]], Any] | WorkerHandlerRegistry,
        *,
        max_workers: int = 1,
        lease_ttl_seconds: int = 60,
        max_attempts: int = 3,
        poll_interval: float = 0.05,
        worker_prefix: str = "persistent-worker",
    ):
        if isinstance(handler, WorkerHandlerRegistry):
            self.handler_registry = handler
            resolved_handler = handler.dispatch
        else:
            self.handler_registry = None
            resolved_handler = handler
        if not callable(resolved_handler):
            raise TypeError("handler 必须可调用")
        if max_workers < 1:
            raise ValueError("max_workers 必须 >= 1")
        if lease_ttl_seconds < 1:
            raise ValueError("lease_ttl_seconds 必须 >= 1")
        if max_attempts < 1:
            raise ValueError("max_attempts 必须 >= 1")
        self.handler = resolved_handler
        self.lease_ttl_seconds = lease_ttl_seconds
        self.max_attempts = max_attempts
        self.poll_interval = max(0.01, poll_interval)
        self._stop_event = threading.Event()
        self._workers = []
        for index in range(max_workers):
            worker_id = f"{worker_prefix}-{uuid.uuid4().hex[:8]}-{index}"
            thread = threading.Thread(
                target=self._worker_loop,
                args=(worker_id,),
                name=worker_id,
                daemon=True,
            )
            self._workers.append(thread)
            thread.start()

    def submit(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        job_id: str | None = None,
        run_id: str = "",
        session_id: str = "",
        owner_id: str = "",
        priority: int = 0,
        payload_version: int = 1,
    ) -> PersistentJobHandle:
        resolved_id = job_id or "j" + uuid.uuid4().hex
        checkpoint_store.enqueue_worker_job(
            resolved_id,
            kind=kind,
            payload=payload,
            run_id=run_id,
            session_id=session_id,
            owner_id=owner_id,
            priority=priority,
            payload_version=payload_version,
        )
        return PersistentJobHandle(resolved_id)

    def shutdown(self, *, wait: bool = True) -> None:
        self._stop_event.set()
        if wait:
            for worker in self._workers:
                worker.join(timeout=max(1.0, self.lease_ttl_seconds))
        self._workers = []

    def _worker_loop(self, worker_id: str) -> None:
        while not self._stop_event.is_set():
            job = checkpoint_store.claim_worker_job(
                worker_id, ttl_seconds=self.lease_ttl_seconds,
            )
            if job is None:
                self._stop_event.wait(self.poll_interval)
                continue
            guard = _PersistentLeaseGuard(
                job["job_id"], worker_id,
                ttl_seconds=self.lease_ttl_seconds,
            )
            guard.start()
            try:
                if job["cancel_requested"]:
                    checkpoint_store.mark_worker_job_cancelled(
                        job["job_id"], worker_id,
                    )
                    continue
                result = self.handler(job)
                guard.ensure_active()
                if not checkpoint_store.complete_worker_job(
                    job["job_id"], worker_id, result,
                ):
                    raise SupervisorError("worker job 已失去 lease，不能完成")
            except RetryableWorkerError as err:
                try:
                    checkpoint_store.retry_worker_job(
                        job["job_id"], worker_id, str(err),
                        max_attempts=self.max_attempts,
                    )
                except checkpoint_store.CheckpointError:
                    pass
            except BaseException as err:
                try:
                    checkpoint_store.fail_worker_job(
                        job["job_id"], worker_id, str(err),
                    )
                except checkpoint_store.CheckpointError:
                    pass
            finally:
                guard.stop()


class _PersistentLeaseGuard:
    def __init__(self, job_id: str, worker_id: str, *, ttl_seconds: int):
        self.job_id = job_id
        self.worker_id = worker_id
        self.ttl_seconds = ttl_seconds
        self.error: BaseException | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        self._thread = threading.Thread(
            target=self._loop,
            name=f"job-heartbeat:{self.job_id}",
            daemon=True,
        )
        self._thread.start()
        return self

    def _loop(self):
        interval = max(0.05, min(self.ttl_seconds / 3, 5.0))
        while not self._stop_event.wait(interval):
            try:
                if not checkpoint_store.renew_worker_job(
                    self.job_id, self.worker_id, ttl_seconds=self.ttl_seconds,
                ):
                    self.error = SupervisorError("worker job lease 已失效")
                    return
            except BaseException as err:
                self.error = err
                return

    def ensure_active(self):
        if self.error is not None:
            raise self.error

    def stop(self):
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=max(1.0, self.ttl_seconds / 3 + 0.5))
            self._thread = None
