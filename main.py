"""对外服务：接口一览。

  账号（组件⑦，不需要登录也能访问）
  /auth/register —— 注册（**必须带邀请码**，这是准入的唯一入口）
  /auth/login    —— 登录，换回一个 token
  /auth/me       —— 用 token 换当前用户（前端刷新页面时用它判断"我还登录着吗"）
  /auth/logout   —— 退出，token 立刻作废

  业务（都要登录，门禁在 require_user 里）
  /ask             —— 单纯问模型一句（不走工具、不记历史）
  /agent           —— 走完整 Agent 循环，带会话记忆（模型自己决定调哪个工具）
  /agent/jobs      —— 提交可恢复的异步 Agent job，按 job_id 查询/取消
  /sessions        —— 看看自己有哪些会话
  /traces          —— 看看最近几次请求是怎么跑的（黑匣子）
  /traces/{id}     —— 看某一次请求的完整过程

注意这里没有出现任何"模型地址、参数、超时" —— 那些细节全在连接器里。

组件⑤（兜底与限流）在这一层做了两件事：
  1. 排队闸门：本地只有一块显卡，一次只放一个请求进来，后来的排队等；
     等太久就明确回 429，而不是让它一直挂着
  2. 全局兜底：任何没预料到的异常都转成统一结构返回，不把 Python 堆栈甩给用户

门禁放在这一层而不是只做在前端页面上：
    前端那个"没登录就跳回登录页"只是体验，拦不住任何人——
    随便一个 curl 就能绕过。真正说了算的是服务端每个业务接口都验一遍 token。
    这两件事不是二选一，是"前端管好看、后端管算数"。
"""

import json
import queue
import threading
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import agent_loop
import auth_store
import checkpoint_store
import config
import errors
import model_client
import memory_store
from run_events import project_worker_job_events
import session_store
import tools
import tracer as trace_store
from worker_supervisor import (
    PersistentWorkerSupervisor,
    SupervisorQueueFull,
    WorkerHandlerRegistry,
    WorkerSupervisor,
)

app = FastAPI(title="Spark-X2.5 本地助手")


@app.on_event("startup")
def _cleanup_trace_retention():
    """应用启动时清理过期 Trace；清理失败不能阻断服务启动。"""
    try:
        trace_store.cleanup_old()
    except Exception as err:
        print(f"[trace] 启动清理失败（不影响服务）：{type(err).__name__}: {err}")

# 允许跨域：本地应用，任何来源都放行。
# 这样即使前端页面不是从 5174 打开的（比如嵌在别的预览面板里），也能直连 8000 的接口。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 单进程推理 supervisor：一个运行中的 worker，另有一个排队位。
_worker_supervisor = WorkerSupervisor(max_workers=1, max_queue=1)
_persistent_worker_registry = WorkerHandlerRegistry()
_persistent_worker_supervisor = None
_persistent_worker_lock = threading.Lock()


class AskRequest(BaseModel):
    text: str           # 用户问的话
    model_name: str | None = None   # 可选：指定用哪个模型档位（4B / 1.7B）


class AgentRequest(BaseModel):
    text: str
    session_id: str | None = None   # 不传就自动新建一个会话，编号会在返回里给你
    skill: str | None = None        # 技能 id（见 /skills）；不传=通用助手
    resume_run_id: str | None = None
    resume_answer: str | None = None


class AgentJobRequest(AgentRequest):
    priority: int = 0


class CancelRunRequest(BaseModel):
    reason: str = "user_requested"


class RegisterRequest(BaseModel):
    username: str
    password: str
    invite_code: str         # 注册的唯一门槛，不能为空（服务端会再验一次）


class LoginRequest(BaseModel):
    username: str
    password: str


class MemoryReviewRequest(BaseModel):
    approve: bool


# ---------------------------------------------------------------- 门禁（组件⑦）


def _bearer_token(request: Request):
    """从请求头里抠出 token。

    标准写法是 `Authorization: Bearer <token>`；
    也接受直接把 token 塞进 `X-Auth-Token`（方便一些工具不写前缀）。
    """
    header = request.headers.get("Authorization", "").strip()
    if header:
        parts = header.split(None, 1)          # 按空白切一刀，兼容大小写不同的 Bearer
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
        return header.strip()                  # 没写 Bearer 前缀也认，宽松一点
    return request.headers.get("X-Auth-Token", "").strip()


def current_user_or_none(request: Request):
    """解析当前登录用户；没登录/凭证失效都返回 None（不抛错）。"""
    return auth_store.verify_token(_bearer_token(request))


def require_user(request: Request):
    """业务接口的门禁：必须登录。

    AUTH_REQUIRED=false 时放行匿名请求（返回一个占位用户），
    这样用 curl 裸调后端排查问题不用先去注册账号。
    """
    user = current_user_or_none(request)
    if user:
        return user
    if not config.AUTH_REQUIRED:
        return {"id": 0, "username": "匿名调试", "created_at": None, "invite_code": None}
    raise HTTPException(status_code=401, detail=errors.MSG_NEED_LOGIN)


def require_memory_user(request: Request):
    """Memory must never be shared through the anonymous debug identity."""
    user = current_user_or_none(request)
    if user is None:
        raise HTTPException(status_code=401, detail=errors.MSG_NEED_LOGIN)
    return user


@app.post("/auth/register")
def auth_register(req: RegisterRequest):
    """注册：邀请码不对就到此为止，账号根本不会被创建。"""
    try:
        return auth_store.register(req.username, req.password, req.invite_code)
    except auth_store.AuthError as err:
        # 400 = 用户自己填错了（邀请码不对/用户名重复/密码太短），文案可以直接显示
        raise HTTPException(status_code=400, detail=str(err))


@app.post("/auth/login")
def auth_login(req: LoginRequest):
    """登录，换回一个 token。前端把它存起来，之后每个业务请求都带上。"""
    try:
        return auth_store.login(req.username, req.password)
    except auth_store.AuthError as err:
        raise HTTPException(status_code=401, detail=str(err))


@app.get("/auth/me")
def auth_me(user: dict = Depends(require_user)):
    """用当前 token 换用户信息。前端刷新页面时先调这个，成功就说明还登录着。"""
    return {"user": user}


@app.post("/auth/logout")
def auth_logout(request: Request):
    """退出登录：删掉服务端这张 token，立刻失效（不是只清本地缓存）。"""
    auth_store.revoke_token(_bearer_token(request))
    return {"ok": True}


@app.get("/auth/invites")
def auth_invites(user: dict = Depends(require_user)):
    """看邀请码的发放与消耗情况（还剩几张、谁用了多少）。"""
    return {"invites": auth_store.list_invites(), "user_count": auth_store.user_count()}


@app.get("/health")
def health():
    """健康检查：顺便告诉调用方模型地址在哪，方便排查。"""
    return {"status": "ok", "model_url": config.MODEL_URL}


@app.get("/skills")
def skills(user: dict = Depends(require_user)):
    """技能列表（登录后可见）。前端拿它渲染技能选择器，agent 请求里带上 skill id。"""
    return {"skills": tools.get_skills(), "default": tools.DEFAULT_SKILL}


def _run_agent_request(
    req: AgentRequest, user: dict, *, emit=None, run_id_override=None,
):
    """准备会话并执行一次 Agent；同步和 SSE 入口共用这条路径。"""
    queue_wait_seconds = _worker_supervisor.current_job_metrics().get(
        "queue_wait_seconds"
    )
    owner = user["username"]
    session_id = req.session_id
    if req.resume_run_id and not session_id:
        raise checkpoint_store.CheckpointError("恢复运行时必须提供原 session_id")
    if not session_id or not session_store.session_exists(session_id, owner=owner):
        session_id = session_store.create_session(title=req.text, owner=owner)
    if emit is not None:
        emit({"type": "session", "session_id": session_id})

    history = session_store.load_history(session_id, include_ids=True)
    history_summary = session_store.load_summary(session_id)
    outcome = agent_loop.run(
        req.text, history=history, resume_answer=req.resume_answer, verbose=False,
        emit=emit, skill=req.skill, session_id=session_id,
        resume_run_id=req.resume_run_id,
        owner_id=owner if user.get("id") != 0 else "",
        history_summary=history_summary,
        run_id_override=run_id_override,
    )
    outcome = {**outcome, "queue_wait_seconds": queue_wait_seconds}
    session_store.save_turn(session_id, req.text, outcome)
    trace_store.record_trace(session_id, req.text, outcome, owner=owner)
    return {**outcome, "session_id": session_id}


def _run_persistent_agent_job(job: dict):
    """从 durable payload 重建 Agent 请求；不把 callable 或历史写入队列。"""
    owner = job.get("owner_id", "")
    if not owner:
        raise checkpoint_store.CheckpointError("durable agent job 缺少 owner_id")
    request = AgentRequest(**job.get("payload", {}))
    return _run_agent_request(
        request,
        {"id": 1, "username": owner},
        run_id_override=job.get("run_id") or None,
    )


def _get_persistent_worker_supervisor() -> PersistentWorkerSupervisor:
    global _persistent_worker_supervisor
    with _persistent_worker_lock:
        if _persistent_worker_supervisor is None:
            if not _persistent_worker_registry.describe():
                _persistent_worker_registry.register("agent", _run_persistent_agent_job)
            _persistent_worker_supervisor = PersistentWorkerSupervisor(
                _persistent_worker_registry,
                max_workers=1,
                max_attempts=3,
                poll_interval=0.05,
            )
        return _persistent_worker_supervisor


def _owned_worker_job(job_id: str, user: dict) -> dict:
    job = checkpoint_store.load_worker_job(job_id)
    if job is None or job.get("owner_id") != user["username"]:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


def _submit_work(fn):
    try:
        return _worker_supervisor.submit(
            fn, timeout=config.QUEUE_WAIT_SECONDS,
        )
    except SupervisorQueueFull as err:
        raise HTTPException(
            status_code=429,
            detail=errors.MSG_QUEUE_TIMEOUT.format(seconds=config.QUEUE_WAIT_SECONDS),
        ) from err


def _wait_work(handle):
    """等待任务并把 supervisor 的排队指标带回同步响应。"""
    result = handle.wait()
    if isinstance(result, dict):
        result = {
            **result,
            "queue_wait_seconds": handle.snapshot().get("queue_wait_seconds"),
        }
    return result


@app.post("/ask")
def ask(req: AskRequest, user: dict = Depends(require_user)):
    """业务接口：收一句话，回一个统一结构。"""
    try:
        handle = _submit_work(
            lambda: model_client.ask_model(req.text, model_name=req.model_name)
        )
        return _wait_work(handle)
    except model_client.ModelError as err:
        # 把连接器的中文提示原样透出去，前端能直接显示给用户
        raise HTTPException(status_code=503, detail=str(err))


@app.post("/agent")
def agent(req: AgentRequest, user: dict = Depends(require_user)):
    """Agent 接口：带记忆。

    流程：排队 → 找到/新建会话 → 取出历史 → 跑循环 → 把这一轮存档 → 返回结果和会话编号

    会话按人隔离：只有 owner 是自己的会话才能续聊。
    否则只要猜到别人的 session_id，就能把自己接进别人的上下文里。
    """
    if not tools.is_valid_skill(req.skill):
        raise HTTPException(status_code=400, detail=f"没有这个技能：{req.skill}")
    if req.resume_run_id and not req.session_id:
        raise HTTPException(status_code=400, detail="恢复运行时必须提供原 session_id")
    try:
        return _wait_work(_submit_work(lambda: _run_agent_request(req, user)))
    except model_client.ModelError as err:
        trace_store.record_error(
            req.session_id, req.text, str(err), owner=user["username"]
        )
        raise HTTPException(status_code=503, detail=str(err))
    except (session_store.SessionError, checkpoint_store.CheckpointError) as err:
        trace_store.record_error(
            req.session_id, req.text, str(err), owner=user["username"]
        )
        raise HTTPException(status_code=500, detail=str(err))


@app.post("/agent/jobs", status_code=202)
def submit_agent_job(req: AgentJobRequest, user: dict = Depends(require_memory_user)):
    """提交可跨进程恢复的 Agent job；原 /agent 同步协议保持不变。"""
    if not tools.is_valid_skill(req.skill):
        raise HTTPException(status_code=400, detail=f"没有这个技能：{req.skill}")
    if req.resume_run_id and not req.session_id:
        raise HTTPException(status_code=400, detail="恢复运行时必须提供原 session_id")
    if req.priority < -100 or req.priority > 100:
        raise HTTPException(status_code=400, detail="priority 必须在 -100 到 100 之间")
    owner = user["username"]
    session_id = req.session_id
    if session_id and not session_store.session_exists(session_id, owner=owner):
        raise HTTPException(status_code=404, detail="会话不存在，或者它不属于当前账号")
    if not session_id:
        session_id = session_store.create_session(title=req.text, owner=owner)
    run_id = req.resume_run_id or "r" + uuid.uuid4().hex
    payload = req.dict(exclude={"priority"})
    payload["session_id"] = session_id
    try:
        handle = _get_persistent_worker_supervisor().submit(
            "agent", payload, run_id=run_id, session_id=session_id,
            owner_id=owner, priority=req.priority,
        )
        return {
            "job_id": handle.job_id,
            "kind": "agent",
            "status": "queued",
            "priority": req.priority,
            "run_id": run_id,
            "session_id": session_id,
        }
    except checkpoint_store.WorkerQuotaExceeded as err:
        raise HTTPException(
            status_code=429,
            detail={
                "code": "worker_quota_exceeded",
                "scope": err.scope_type,
                "limit": err.limit_name,
                "current": err.current,
                "max": err.limit,
            },
        ) from err
    except checkpoint_store.CheckpointError as err:
        raise HTTPException(status_code=500, detail=str(err)) from err


@app.get("/jobs/{job_id}")
def worker_job_status(job_id: str, user: dict = Depends(require_memory_user)):
    """查询自己的 durable job；不返回 payload，避免请求正文成为状态泄漏。"""
    job = _owned_worker_job(job_id, user)
    return {
        "job_id": job["job_id"], "kind": job["kind"],
        "run_id": job["run_id"], "session_id": job["session_id"],
        "status": job["status"], "priority": job["priority"],
        "payload_version": job["payload_version"], "attempt": job["attempt"],
        "worker_id": job["worker_id"], "lease_expires_at": job["lease_expires_at"],
        "cancel_requested": job["cancel_requested"],
        "cancel_reason": job["cancel_reason"], "result": job["result"],
        "error": job["error"], "created_at": job["created_at"],
        "updated_at": job["updated_at"],
    }


@app.get("/jobs/{job_id}/events")
def worker_job_events(
    job_id: str, after_event_id: int = 0, limit: int = 100,
    user: dict = Depends(require_memory_user),
):
    _owned_worker_job(job_id, user)
    if after_event_id < 0:
        raise HTTPException(status_code=400, detail="after_event_id 不能小于 0")
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=400, detail="limit 必须在 1 到 200 之间")
    try:
        events = checkpoint_store.list_worker_job_events(
            job_id, after_event_id=max(0, after_event_id), limit=limit,
        )
    except checkpoint_store.CheckpointError as err:
        raise HTTPException(status_code=500, detail=str(err)) from err
    return {
        "events": events,
        "run_events": [event.to_dict() for event in project_worker_job_events(events)],
        "next_event_id": events[-1]["event_id"] if events else max(0, after_event_id),
    }


@app.get("/jobs/{job_id}/stream")
def worker_job_stream(
    job_id: str, after_event_id: int = 0,
    user: dict = Depends(require_memory_user),
):
    """以标准 RunEvent 信封流式输出 durable job 生命周期事件。"""
    _owned_worker_job(job_id, user)
    if after_event_id < 0:
        raise HTTPException(status_code=400, detail="after_event_id 不能小于 0")

    def generate():
        cursor = after_event_id
        idle_polls = 0
        while idle_polls < 600:
            events = checkpoint_store.list_worker_job_events(
                job_id, after_event_id=cursor, limit=100,
            )
            for raw_event, event in zip(events, project_worker_job_events(events)):
                cursor = raw_event["event_id"]
                yield (
                    f"id: {cursor}\n"
                    "event: run_event\n"
                    f"data: {json.dumps(event.to_dict(), ensure_ascii=False)}\n\n"
                )
            job = _owned_worker_job(job_id, user)
            if job["status"] in {"completed", "failed", "cancelled"} and not events:
                break
            if events:
                idle_polls = 0
            else:
                idle_polls += 1
                yield ": ping\n\n"
                threading.Event().wait(0.1)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/jobs/{job_id}/cancel")
def cancel_worker_job(
    job_id: str, req: CancelRunRequest | None = None,
    user: dict = Depends(require_memory_user),
):
    existing = _owned_worker_job(job_id, user)
    reason = (req.reason if req is not None else "user_requested").strip()
    try:
        job = checkpoint_store.cancel_worker_job(
            job_id, reason=reason or "user_requested",
            requested_by=user["username"],
        )
    except checkpoint_store.CheckpointError as err:
        raise HTTPException(status_code=500, detail=str(err)) from err
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if existing.get("run_id") and existing["status"] not in (
        "completed", "failed", "cancelled",
    ):
        checkpoint_store.request_run_cancel(
            existing["run_id"],
            reason=reason or "user_requested",
            requested_by=user["username"],
        )
    return {
        "job_id": job_id, "status": job["status"],
        "cancel_requested": job["cancel_requested"],
        "reason": job["cancel_reason"],
    }


@app.post("/agent/stream")
def agent_stream(req: AgentRequest, user: dict = Depends(require_user)):
    """Agent 接口的流式版（SSE）：老 /agent 原样保留，两者共用同一个 agent_loop。

    套路是经典的"线程 + 队列"桥接：
      排队闸门先拿（拿不到照样 429）→ 开工作线程跑 agent_loop.run(emit=...)，
      事件写进队列 → 生成器从队列读，转成 SSE 帧吐给前端。
    客户端中途断开也不怕：工作线程会把这一轮跑完并正常存档，会话记录不丢。

    SSE 帧格式：`data: {JSON}\n\n`，事件类型见 docs/plans/2026-09-16-streaming.md；
    最后一帧永远是 done（带全量结果）或 error。
    """
    if not tools.is_valid_skill(req.skill):
        raise HTTPException(status_code=400, detail=f"没有这个技能：{req.skill}")
    if req.resume_run_id and not req.session_id:
        raise HTTPException(status_code=400, detail="恢复运行时必须提供原 session_id")

    events = queue.Queue()

    def _put(event: dict):
        events.put("data: " + json.dumps(event, ensure_ascii=False) + "\n\n")

    def worker():
        try:
            outcome = _run_agent_request(req, user, emit=_put)
            _put({"type": "done", **outcome})
        except (
            model_client.ModelError, session_store.SessionError, checkpoint_store.CheckpointError,
        ) as err:
            trace_store.record_error(
                req.session_id, req.text, str(err), owner=user["username"]
            )
            _put({"type": "error", "message": str(err)})
        except Exception as exc:
            print(f"[兜底] /agent/stream 出现未预期异常：{errors.short_error(exc)}")
            _put({"type": "error", "message": errors.MSG_INTERNAL})
        finally:
            events.put(None)          # 哨兵：生成器见到就收尾

    _submit_work(worker)

    def generate():
        while True:
            try:
                item = events.get(timeout=15)
            except queue.Empty:
                yield ": ping\n\n"    # SSE 注释行：长时间没事件也保住连接
                continue
            if item is None:
                break
            yield item

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/traces")
def traces(limit: int = 10, user: dict = Depends(require_user)):
    """看最近几次请求的运行汇总。"""
    return {"traces": trace_store.list_traces(limit, owner=user["username"])}


@app.get("/traces/stats")
def trace_stats(days: int = 7, user: dict = Depends(require_user)):
    """看最近几天的统计：平均轮数、耗时、工具调用排行、结束原因分布。"""
    return trace_store.stats(days, owner=user["username"])


@app.get("/traces/{trace_id}")
def trace_detail(trace_id: str, user: dict = Depends(require_user)):
    """看某一次请求的完整过程（每一步都记录下来）。"""
    detail = trace_store.get_trace(trace_id, owner=user["username"])
    if not detail:
        raise HTTPException(status_code=404, detail=f"没有找到编号为 {trace_id} 的记录")
    return detail


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    """全局兜底：任何没预料到的异常，都转成统一结构，不暴露 Python 堆栈。

    注意：这里必须留下日志，否则真正的 bug 会被静默吞掉（组件⑥会接手这件事）。
    """
    print(f"[兜底] 处理 {request.url.path} 时出现未预期异常：{errors.short_error(exc)}")
    return JSONResponse(status_code=500, content={"detail": errors.MSG_INTERNAL})


@app.get("/sessions")
def sessions(limit: int = 20, user: dict = Depends(require_user)):
    """列出自己的会话，方便看都聊过什么。"""
    return {"sessions": session_store.list_sessions(limit, owner=user["username"])}


@app.get("/memories/candidates")
def memory_candidates(user: dict = Depends(require_memory_user)):
    try:
        return {"candidates": memory_store.list_candidates(user["username"])}
    except memory_store.MemoryError as err:
        raise HTTPException(status_code=500, detail=str(err)) from err


@app.get("/memories")
def active_memories(user: dict = Depends(require_memory_user)):
    try:
        return {"memories": [
            item.to_dict() for item in memory_store.list_active(user["username"])
        ]}
    except memory_store.MemoryError as err:
        raise HTTPException(status_code=500, detail=str(err)) from err


@app.delete("/memories/{memory_id}")
def delete_memory(memory_id: str, user: dict = Depends(require_memory_user)):
    try:
        if not memory_store.delete(user["username"], memory_id):
            raise HTTPException(status_code=404, detail="记忆不存在或不属于当前账号")
        return {"deleted": True}
    except memory_store.MemoryError as err:
        raise HTTPException(status_code=500, detail=str(err)) from err


@app.post("/memories/candidates/{candidate_id}/review")
def review_memory(candidate_id: str, req: MemoryReviewRequest,
                  user: dict = Depends(require_memory_user)):
    try:
        item = memory_store.review(user["username"], candidate_id, approve=req.approve)
        return {"approved": req.approve, "memory": item.to_dict() if item else None}
    except memory_store.MemoryError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err


@app.get("/sessions/{session_id}/messages")
def session_messages(session_id: str, limit: int = 100, user: dict = Depends(require_user)):
    """看某个会话存了哪些消息（前端切换会话时用来恢复界面）。"""
    if not session_store.session_exists(session_id, owner=user["username"]):
        raise HTTPException(status_code=404, detail="会话不存在，或者它不属于当前账号")
    return {"messages": session_store.get_messages(session_id, limit)}


@app.get("/sessions/{session_id}/pending-run")
def session_pending_run(session_id: str, user: dict = Depends(require_user)):
    """刷新后从服务端恢复该会话最新的用户待答运行。"""
    if not session_store.session_exists(session_id, owner=user["username"]):
        raise HTTPException(status_code=404, detail="会话不存在，或者它不属于当前账号")
    try:
        state = checkpoint_store.load_latest_paused_checkpoint(session_id)
    except checkpoint_store.CheckpointError as err:
        raise HTTPException(status_code=500, detail=str(err))
    if state is None:
        return {"pending": False, "run_id": None}
    return {
        "pending": True,
        "run_id": state.run_id,
        "question": state.pending_user_question,
        "input_kind": state.pending_input_kind,
        "state_version": state.state_version,
    }


def _owned_run(run_id: str, user: dict):
    try:
        state = checkpoint_store.load_checkpoint(run_id)
    except checkpoint_store.CheckpointError as err:
        raise HTTPException(status_code=500, detail=str(err))
    if state is None or not state.session_id:
        raise HTTPException(status_code=404, detail="运行不存在")
    if not session_store.session_exists(state.session_id, owner=user["username"]):
        raise HTTPException(status_code=404, detail="运行不存在，或者它不属于当前账号")
    return state


@app.get("/runs/{run_id}")
def run_status(run_id: str, user: dict = Depends(require_user)):
    """查询自己的运行状态；返回控制面摘要，不返回目标或工具正文。"""
    state = _owned_run(run_id, user)
    return {
        "run_id": state.run_id,
        "task_id": state.task_id,
        "session_id": state.session_id,
        "status": state.status,
        "phase": state.phase,
        "state_version": state.state_version,
        "pending_input_kind": state.pending_input_kind,
        "cancel": checkpoint_store.load_run_control(run_id),
        "lease": checkpoint_store.load_lease(run_id),
    }


@app.post("/runs/{run_id}/cancel")
def cancel_run(
    run_id: str,
    req: CancelRunRequest | None = None,
    user: dict = Depends(require_user),
):
    """请求取消自己的运行；worker 在下一个安全边界停止。"""
    state = _owned_run(run_id, user)
    if state.status in ("completed", "failed"):
        return {
            "run_id": run_id,
            "cancel_requested": False,
            "status": state.status,
            "message": "运行已经结束",
        }
    reason = (req.reason if req is not None else "user_requested").strip()
    checkpoint_store.request_run_cancel(
        run_id, reason=reason or "user_requested", requested_by=user["username"],
    )
    return {
        "run_id": run_id,
        "cancel_requested": True,
        "reason": reason or "user_requested",
        "status": state.status,
    }


@app.get("/sessions/{session_id}/task-ledger")
def session_task_ledger(session_id: str, user: dict = Depends(require_user)):
    """返回会话最新的紧凑任务状态，供刷新后的前端恢复步骤条。"""
    if not session_store.session_exists(session_id, owner=user["username"]):
        raise HTTPException(status_code=404, detail="会话不存在，或者它不属于当前账号")
    try:
        event = checkpoint_store.load_latest_task_ledger_event_for_session(session_id)
    except checkpoint_store.CheckpointError as err:
        raise HTTPException(status_code=500, detail=str(err))
    if event is None:
        return {"ledger": None}
    return {
        "ledger": {
            "task_id": event.task_id,
            "ledger_event_id": event.event_id,
            "ledger_event_type": event.event_type,
            "state_version": event.state_version,
            "ledger_version": event.ledger_version,
            **event.payload,
        }
    }


# ---------------------------------------------------------------- 移动端文件 API

# 给手机端翻电脑 notes 目录用的四个口子。
# 安全底线不另写一套：路径校验直接复用 tools.py 的白名单（只放行 notes 目录、
# 只放行文本后缀），登录门禁复用 require_user。这里只负责"翻译"成 HTTP。


def _rel_dir(target: Path) -> str:
    """绝对路径 → 手机端写法（如 "E:/workbuddy/proj"），见 tools.access_rel。"""
    return tools.access_rel(target)


def _tool_error(err: tools.ToolError):
    return HTTPException(status_code=400, detail=str(err))


@app.get("/api/files")
def files_list(dir: str = "", user: dict = Depends(require_user)):
    """列目录：只看这一层，返回 JSON 而不是文字。

    dir 为空 = 虚拟根，列出所有可访问的盘/目录；否则列出该目录这一层。
    """
    if not dir.strip():
        return {"dir": "", "entries": tools.access_root_entries()}
    try:
        target = tools._access_dir(dir)
    except tools.ToolError as err:
        raise _tool_error(err)
    entries = []
    for item in sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
        # 系统目录（如 C:\System Volume Information）读不到元数据是正常的，
        # 不能让一个条目把整次列目录拖垮，读不到就给 None。
        try:
            is_dir = item.is_dir()
            stat = item.stat()
        except OSError:
            continue
        if is_dir:
            entries.append({
                "name": item.name,
                "path": _rel_dir(item),
                "type": "dir",
                "size": None,
                "mtime": int(stat.st_mtime),
            })
        else:
            entries.append({
                "name": item.name,
                "path": _rel_dir(item),
                "type": "file",
                "size": stat.st_size,
                "mtime": int(stat.st_mtime),
            })
    return {"dir": _rel_dir(target), "entries": entries}


@app.get("/api/files/read")
def files_read(path: str, max_lines: int = tools.MAX_READ_LINES,
               user: dict = Depends(require_user)):
    """读文件：截断时告诉调用方全文有几行。"""
    try:
        fp = tools._access_path(path)
    except tools.ToolError as err:
        raise _tool_error(err)
    all_lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
    shown = all_lines[:max_lines]
    return {
        "path": _rel_dir(fp),
        "content": "\n".join(shown),
        "total_lines": len(all_lines),
        "truncated": len(all_lines) > max_lines,
    }


@app.get("/api/files/download")
def files_download(path: str, user: dict = Depends(require_user)):
    """下载：按附件返回，让手机把它当文件存下来。"""
    try:
        fp = tools._access_path(path)
    except tools.ToolError as err:
        raise _tool_error(err)
    return FileResponse(fp, filename=fp.name, media_type="application/octet-stream")


@app.post("/api/files/upload")
async def files_upload(dir: str = Form(""), file: UploadFile = File(...),
                       user: dict = Depends(require_user)):
    """上传：只收白名单后缀的文本文件，同名已存在就拒绝（防止覆盖）。"""
    name = Path(file.filename or "").name
    if not name or name in (".", ".."):
        raise HTTPException(status_code=400, detail="文件名不合法")
    if Path(name).suffix.lower() not in tools.ALLOWED_SUFFIXES:
        allowed = "、".join(sorted(tools.ALLOWED_SUFFIXES))
        raise HTTPException(status_code=400, detail=f"只能上传文本文件（{allowed}）")
    try:
        target = tools._access_dir(dir)
    except tools.ToolError as err:
        raise _tool_error(err)
    dest = target / name
    if dest.exists():
        raise HTTPException(status_code=400, detail="同名文件已存在，换个名字或先删掉旧的")
    content = await file.read()
    if len(content) > tools.MAX_FILE_BYTES:
        raise HTTPException(status_code=400, detail="文件太大，超过了 1MB 上限")
    try:
        dest.write_bytes(content)
    except OSError as err:
        raise HTTPException(status_code=500, detail=f"写入失败：{type(err).__name__}: {err}")
    return {"ok": True, "path": _rel_dir(dest), "size": len(content)}


class WorkRootRequest(BaseModel):
    path: str = ""   # 相对访问根的目录；空串 = 还原默认笔记根


@app.get("/api/workroot")
def get_workroot(user: dict = Depends(require_user)):
    """当前工作根标签（前端初始态用来展示 agent 会在哪动手）。"""
    return {"work_root": tools.get_work_root_str()}


@app.post("/api/workroot")
def set_workroot(req: WorkRootRequest, user: dict = Depends(require_user)):
    """把 agent 的工作根切到访问根内选定的目录（手机端"设为任务点"）。"""
    try:
        label = tools.set_work_root(req.path)
    except tools.ToolError as err:
        raise _tool_error(err)
    return {"ok": True, "work_root": label}


# ---------------------------------------------------------------- 前端静态托管

# 生产模式下后端顺便把前端页面也管了：单一端口（8000），手机扫码即达，
# 前端请求同源，不需要 vite 代理。目录不存在（还没 build）就跳过，不影响纯 API 使用。
_DIST = Path(__file__).resolve().parent / "web" / "dist"
if _DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(_DIST), html=True), name="web")
