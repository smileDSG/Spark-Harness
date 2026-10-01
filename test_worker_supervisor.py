"""Worker supervisor 的队列、取消和异常传播测试。"""

import threading

import worker_supervisor


def test_supervisor_is_fifo_and_returns_results():
    supervisor = worker_supervisor.WorkerSupervisor(max_workers=1, max_queue=1)
    started = threading.Event()
    release = threading.Event()
    order = []
    worker_metrics = {}

    def first():
        order.append("first")
        worker_metrics.update(supervisor.current_job_metrics())
        started.set()
        assert release.wait(1)
        return "one"

    def second():
        order.append("second")
        return "two"

    try:
        first_job = supervisor.submit(first, job_id="job-1", timeout=0.1)
        assert started.wait(1)
        assert first_job.snapshot()["queue_wait_seconds"] >= 0
        second_job = supervisor.submit(second, job_id="job-2", timeout=0.1)
        assert second_job.snapshot()["status"] == "queued"
        release.set()
        assert first_job.wait(timeout=1) == "one"
        assert second_job.wait(timeout=1) == "two"
        assert worker_metrics["job_id"] == "job-1"
        assert worker_metrics["queue_wait_seconds"] >= 0
        assert second_job.snapshot()["queue_wait_seconds"] >= 0
        assert order == ["first", "second"]
    finally:
        supervisor.shutdown()


def test_supervisor_rejects_full_queue_and_cancels_queued_job():
    supervisor = worker_supervisor.WorkerSupervisor(max_workers=1, max_queue=1)
    started = threading.Event()
    release = threading.Event()

    def blocking():
        started.set()
        assert release.wait(1)
        return "done"

    try:
        running = supervisor.submit(blocking, job_id="job-running", timeout=0.1)
        assert started.wait(1)
        queued = supervisor.submit(lambda: "queued", job_id="job-queued", timeout=0.1)
        try:
            supervisor.submit(lambda: "full", job_id="job-full", timeout=0)
            raise AssertionError("满队列必须拒绝新任务")
        except worker_supervisor.SupervisorQueueFull:
            pass
        assert queued.cancel()["status"] == "cancelled"
        try:
            queued.wait(timeout=1)
            raise AssertionError("取消任务不应返回结果")
        except worker_supervisor.SupervisorJobCancelled:
            pass
        release.set()
        assert running.wait(timeout=1) == "done"
    finally:
        release.set()
        supervisor.shutdown()


def test_supervisor_propagates_worker_error():
    supervisor = worker_supervisor.WorkerSupervisor(max_workers=1, max_queue=1)

    def broken():
        raise ValueError("worker failed")

    try:
        job = supervisor.submit(broken, job_id="job-error", timeout=0.1)
        try:
            job.wait(timeout=1)
            raise AssertionError("worker 异常必须传给等待方")
        except ValueError as err:
            assert str(err) == "worker failed"
        assert job.snapshot()["status"] == "failed"
    finally:
        supervisor.shutdown()


if __name__ == "__main__":
    test_supervisor_is_fifo_and_returns_results()
    test_supervisor_rejects_full_queue_and_cancels_queued_job()
    test_supervisor_propagates_worker_error()
    print("3 passed")
