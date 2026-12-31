"""RunEvent / EventSink 的确定性测试。"""

from run_events import EventSink, project_worker_job_events
from contracts import TaskLedgerEvent

import agent_loop
import checkpoint_store
import config
import model_client
import sqlite3
import tracer
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from pathlib import Path


def test_sequence_is_monotonic():
    sink = EventSink(run_id="run-1", trace_id="trace-1")

    first = sink.emit("run_started", question="你好")
    second = sink.emit("mode_decided", mode="direct")

    assert first.sequence == 1
    assert second.sequence == 2
    assert [event.sequence for event in sink.events()] == [1, 2]


def test_legacy_callback_receives_compatible_event():
    legacy_events = []
    sink = EventSink(run_id="run-1", trace_id="trace-1", emit=legacy_events.append)

    sink.emit("mode_decided", mode="react", complexity=3)

    assert legacy_events == [
        {"type": "status", "text": "起步档位：react（复杂度 3）"}
    ]


def test_callback_failure_does_not_drop_standard_event():
    def broken_emit(_event):
        raise RuntimeError("consumer disconnected")

    sink = EventSink(run_id="run-1", trace_id="trace-1", emit=broken_emit)

    event = sink.emit("mode_decided", mode="direct", complexity=0)

    assert event.sequence == 1
    assert sink.events() == [event]


def test_event_metadata_is_kept_in_envelope():
    sink = EventSink(run_id="run-1", trace_id="trace-1")

    event = sink.emit(
        "run_finished", stopped_by="done", tokens=12, duration_seconds=0.25
    )

    assert event.tokens == 12
    assert event.duration_seconds == 0.25
    assert event.payload == {"stopped_by": "done"}


def test_model_call_keeps_latency_metadata_without_legacy_sse_event():
    legacy_events = []
    sink = EventSink(run_id="run-model", trace_id="trace-model", emit=legacy_events.append)

    event = sink.accept_legacy({
        "type": "model_call",
        "stage": "react",
        "tokens": 12,
        "duration_seconds": 0.42,
        "ttft_seconds": 0.08,
    })

    assert event.type == "model_call"
    assert event.tokens == 12
    assert event.duration_seconds == 0.42
    assert event.payload["ttft_seconds"] == 0.08
    assert legacy_events == []


def test_skill_rag_citation_are_standard_events_with_legacy_projection():
    """Wave 5：Skill / RAG / Citation 三类结构化事件进入标准事件流并有旧 SSE 出口。"""
    legacy_events = []
    sink = EventSink(run_id="run-wave5", trace_id="trace-wave5", emit=legacy_events.append)

    skill_event = sink.emit("skill_invoked", skill_id="note-research", version="2")
    rag_event = sink.emit(
        "rag_retrieved",
        query="怎么插入图片",
        hit_count=1,
        hits=[{"path": "notes/图片.md", "line": 3, "end_line": 5,
               "heading": "插图", "score": 1.23}],
    )
    citation_event = sink.emit(
        "citation_emitted",
        path="notes/图片.md", line=3, end_line=5, heading="插图", score=1.23,
    )

    assert [e.type for e in sink.events()] == [
        "skill_invoked", "rag_retrieved", "citation_emitted",
    ]
    assert [e.sequence for e in sink.events()] == [1, 2, 3]
    assert skill_event.payload == {"skill_id": "note-research", "version": "2"}
    assert rag_event.payload["hit_count"] == 1
    assert rag_event.payload["hits"][0]["path"] == "notes/图片.md"
    assert citation_event.payload["line"] == 3
    # 旧 SSE 出口拿到可识别的兼容字典
    assert legacy_events == [
        {"type": "skill", "id": "note-research", "version": "2"},
        {"type": "rag", "query": "怎么插入图片", "hit_count": 1,
         "hits": [{"path": "notes/图片.md", "line": 3, "end_line": 5,
                   "heading": "插图", "score": 1.23}]},
        {"type": "citation", "path": "notes/图片.md", "line": 3, "end_line": 5,
         "heading": "插图", "score": 1.23},
    ]


def test_phase_change_is_a_standard_event_with_legacy_projection():
    legacy_events = []
    sink = EventSink(run_id="run-phase", trace_id="trace-phase", emit=legacy_events.append)

    event = sink.emit(
        "phase_changed",
        from_phase="PLANNING",
        to_phase="EXECUTING",
        state_version=3,
    )

    assert event.type == "phase_changed"
    assert event.payload == {
        "from_phase": "PLANNING",
        "to_phase": "EXECUTING",
        "state_version": 3,
    }
    assert legacy_events == [{
        "type": "phase",
        "from_phase": "PLANNING",
        "phase": "EXECUTING",
        "state_version": 3,
    }]


def test_task_ledger_event_projects_to_standard_event_and_sse_shape():
    legacy_events = []
    sink = EventSink(run_id="run-ledger-events", trace_id="trace-ledger-events",
                     emit=legacy_events.append)

    event = sink.accept_task_ledger_event(TaskLedgerEvent(
        event_id=7,
        run_id="run-ledger-events",
        task_id="task-1",
        event_type="paused",
        state_version=3,
        payload={
            "status": "paused",
            "next_action": "ask_user",
            "current_step_id": 2,
            "steps": [{"id": 1, "status": "done"}, {"id": 2, "status": "blocked"}],
            "evidence_count": 2,
            "error_count": 1,
        },
    ))

    assert event.type == "task_ledger_changed"
    assert event.step_id == 2
    assert event.payload["ledger_event_type"] == "paused"
    assert event.payload["evidence_count"] == 2
    assert legacy_events == [{
        "type": "task_ledger",
        "task_id": "task-1",
        "ledger_event_id": 7,
        "ledger_event_type": "paused",
        "state_version": 3,
        "ledger_version": 1,
        "status": "paused",
        "next_action": "ask_user",
        "current_step_id": 2,
        "steps": [{"id": 1, "status": "done"}, {"id": 2, "status": "blocked"}],
        "evidence_count": 2,
        "error_count": 1,
        "step_id": 2,
    }]


def test_worker_job_events_project_to_stable_run_events():
    events = project_worker_job_events([
        {
            "event_id": 4,
            "job_id": "job-1",
            "run_id": "run-1",
            "attempt": 2,
            "worker_id": "worker-2",
            "event_type": "reclaimed",
            "payload": {"worker_id": "worker-2", "attempt": 2},
            "created_at": "2026-09-29T12:00:00",
        },
        {
            "event_id": 9,
            "job_id": "job-1",
            "run_id": "run-1",
            "attempt": 2,
            "worker_id": "worker-2",
            "event_type": "completed",
            "payload": {},
            "created_at": "2026-09-29T12:00:01",
        },
    ])

    assert [event.type for event in events] == ["phase_changed", "run_finished"]
    assert [event.sequence for event in events] == [4, 9]
    assert events[0].payload["job_event_type"] == "reclaimed"
    assert events[0].payload["source_event_id"] == 4
    assert events[0].payload["attempt"] == 2
    assert events[0].payload["worker_id"] == "worker-2"
    assert events[1].payload["stopped_by"] == "done"


def test_worker_job_projection_covers_lifecycle_mapping_and_legacy_metadata():
    raw_events = []
    for event_id, event_type in enumerate(
        ("queued", "lease_expired", "reclaimed", "retry_scheduled", "cancelled", "failed"),
        start=1,
    ):
        raw_events.append({
            "event_id": event_id,
            "job_id": "job-map",
            "run_id": "run-map",
            "event_type": event_type,
            "attempt": event_id,
            "worker_id": f"worker-{event_id}",
            "payload": {},
            "created_at": f"2026-09-29T12:00:0{event_id}",
        })

    projected = project_worker_job_events(raw_events)

    assert [event.type for event in projected] == [
        "run_started", "phase_changed", "phase_changed", "phase_changed",
        "run_finished", "run_failed",
    ]
    assert [event.payload["attempt"] for event in projected] == [1, 2, 3, 4, 5, 6]
    assert [event.payload["worker_id"] for event in projected] == [
        "worker-1", "worker-2", "worker-3", "worker-4", "worker-5", "worker-6",
    ]


def test_legacy_tool_pair_keeps_action_identity():
    legacy_events = []
    sink = EventSink(run_id="run-1", trace_id="trace-1", emit=legacy_events.append)

    sink.accept_legacy({
        "type": "tool_start", "name": "read_note",
        "args": {"path": "a.md"}, "action_id": "call-1",
    })
    sink.accept_legacy({
        "type": "tool_result", "name": "read_note",
        "preview": "正文", "action_id": "call-1",
    })

    action, observation = sink.events()
    assert action.type == "action_requested"
    assert observation.type == "observation_received"
    assert action.action_id == observation.action_id == "call-1"
    assert legacy_events[0]["type"] == "tool_start"
    assert legacy_events[1]["type"] == "tool_result"


def test_agent_run_exposes_standard_events_and_keeps_legacy_stream():
    original_mode = config.LOOP_MODE
    original_chat = model_client.chat
    config.LOOP_MODE = "direct"

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
        if on_delta:
            on_delta("完成")
        return {"text": "完成", "tool_calls": [], "tokens": 3, "seconds": 0.1}

    model_client.chat = fake_chat
    legacy_events = []
    try:
        outcome = agent_loop.run("你好", verbose=False, emit=legacy_events.append)
    finally:
        model_client.chat = original_chat
        config.LOOP_MODE = original_mode

    standard_events = outcome["run_events"]
    assert standard_events[0]["type"] == "run_started"
    assert standard_events[-1]["type"] == "run_finished"
    assert "phase_changed" in [event["type"] for event in standard_events]
    model_events = [event for event in standard_events if event["type"] == "model_call"]
    assert len(model_events) == 1
    assert model_events[0]["tokens"] == 3
    assert model_events[0]["duration_seconds"] == 0.1
    assert "model_call" not in [event["type"] for event in legacy_events]
    assert outcome["context_packs"]
    assert all("context_build_seconds" in pack for pack in outcome["context_packs"])
    assert [event["sequence"] for event in standard_events] == list(
        range(1, len(standard_events) + 1)
    )
    assert "status" in [event["type"] for event in legacy_events]
    assert "delta" in [event["type"] for event in legacy_events]


def test_agent_run_survives_broken_emit_callback():
    original_mode = config.LOOP_MODE
    original_chat = model_client.chat
    config.LOOP_MODE = "direct"

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
        if on_delta:
            on_delta("完成")
        return {"text": "完成", "tool_calls": [], "tokens": 3, "seconds": 0.1}

    def broken_emit(_event):
        raise RuntimeError("consumer disconnected")

    model_client.chat = fake_chat
    try:
        outcome = agent_loop.run("你好", verbose=False, emit=broken_emit)
    finally:
        model_client.chat = original_chat
        config.LOOP_MODE = original_mode

    assert outcome["answer"] == "完成"
    assert outcome["run_events"][-1]["type"] == "run_finished"


def test_agent_run_projects_task_ledger_events_when_checkpoint_enabled():
    original_mode = config.LOOP_MODE
    original_chat = model_client.chat
    original_db = checkpoint_store.DB_FILE
    config.LOOP_MODE = "direct"

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
        if on_delta:
            on_delta("完成")
        return {"text": "完成", "tool_calls": [], "tokens": 3, "seconds": 0.1}

    model_client.chat = fake_chat
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoint.db"
        try:
            outcome = agent_loop.run(
                "你好", verbose=False, session_id="session-ledger-events"
            )
        finally:
            model_client.chat = original_chat
            config.LOOP_MODE = original_mode
            checkpoint_store.DB_FILE = original_db

    ledger_events = [
        event for event in outcome["run_events"] if event["type"] == "task_ledger_changed"
    ]
    assert ledger_events
    assert ledger_events[0]["payload"]["ledger_event_type"] == "created"
    assert all("goal" not in event["payload"] for event in ledger_events)


def test_agent_run_resume_projects_only_incremental_task_ledger_events():
    original_mode = config.LOOP_MODE
    original_chat = model_client.chat
    original_db = checkpoint_store.DB_FILE
    config.LOOP_MODE = "direct"

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
        if on_delta:
            on_delta("已补充文件名，任务完成")
        return {
            "text": "已补充文件名，任务完成",
            "tool_calls": [],
            "tokens": 3,
            "seconds": 0.1,
        }

    model_client.chat = fake_chat
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoint.db"
        try:
            first_legacy = []
            first = agent_loop.run(
                "看看那份",
                verbose=False,
                session_id="session-ledger-resume",
                emit=first_legacy.append,
            )
            assert first["stopped_by"] == "ask_user"
            assert first["run_state"]["task_ledger"] is not None
            first_standard = [
                event for event in first["run_events"]
                if event["type"] == "task_ledger_changed"
            ]
            assert [
                event["payload"]["ledger_event_type"] for event in first_standard
            ] == ["created"]
            assert [event["type"] for event in first_legacy].count("task_ledger") == 1

            persisted_before_resume = checkpoint_store.load_task_ledger_events(first["run_id"])
            assert len(persisted_before_resume) == 1
            first_event_id = persisted_before_resume[0].event_id

            second_legacy = []
            second = agent_loop.run(
                "看看那份",
                resume_answer="计划.md",
                verbose=False,
                session_id="session-ledger-resume",
                resume_run_id=first["run_id"],
                emit=second_legacy.append,
            )
            assert second["stopped_by"] == "done"
            assert second["run_state"]["task_ledger"] is not None
            second_standard = [
                event for event in second["run_events"]
                if event["type"] == "task_ledger_changed"
            ]
            assert second_standard
            assert "created" not in {
                event["payload"]["ledger_event_type"] for event in second_standard
            }
            assert all(
                event["payload"]["ledger_event_id"] > first_event_id
                for event in second_standard
            )
            assert [event["type"] for event in second_legacy].count("task_ledger") == len(
                second_standard
            )

            persisted_after_resume = checkpoint_store.load_task_ledger_events(first["run_id"])
            assert len(persisted_after_resume) == 1 + len(second_standard)
            assert len({event.event_id for event in persisted_after_resume}) == len(
                persisted_after_resume
            )
        finally:
            model_client.chat = original_chat
            config.LOOP_MODE = original_mode
            checkpoint_store.DB_FILE = original_db


def test_agent_run_stops_after_unresolved_checkpoint_conflict():
    original_mode = config.LOOP_MODE
    original_chat = model_client.chat
    original_save = checkpoint_store.save_checkpoint
    original_db = checkpoint_store.DB_FILE
    config.LOOP_MODE = "direct"
    calls = {"chat": 0, "save": 0}

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
        calls["chat"] += 1
        if on_delta:
            on_delta("完成")
        return {
            "text": "完成",
            "tool_calls": [],
            "tokens": 3,
            "seconds": 0.1,
        }

    model_client.chat = fake_chat
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoint.db"
        try:
            first = agent_loop.run(
                "看看那份",
                verbose=False,
                session_id="session-ledger-conflict",
            )
            assert first["stopped_by"] == "ask_user"
            before = checkpoint_store.load_checkpoint(first["run_id"])
            assert before is not None

            def always_conflict(state, *, expected_state_version=None):
                calls["save"] += 1
                raise checkpoint_store.CheckpointConflictError(
                    state.run_id,
                    int(expected_state_version or 0),
                    state.state_version + 1,
                )

            checkpoint_store.save_checkpoint = always_conflict
            second = agent_loop.run(
                "看看那份",
                resume_answer="计划.md",
                verbose=False,
                session_id="session-ledger-conflict",
                resume_run_id=first["run_id"],
            )

            assert second["stopped_by"] == "checkpoint_conflict"
            assert second["checkpoint_conflict"]["attempts"] == 3
            assert second["run_events"][-1]["type"] == "run_finished"
            assert second["run_events"][-1]["payload"]["stopped_by"] == (
                "checkpoint_conflict"
            )
            assert calls["chat"] == 1
            assert calls["save"] == 3

            after = checkpoint_store.load_checkpoint(first["run_id"])
            assert after is not None
            assert after.state_version == before.state_version
            assert after.status == before.status == "paused"
        finally:
            checkpoint_store.save_checkpoint = original_save
            model_client.chat = original_chat
            config.LOOP_MODE = original_mode
            checkpoint_store.DB_FILE = original_db


def test_agent_run_reloads_and_retries_after_one_checkpoint_conflict():
    original_mode = config.LOOP_MODE
    original_chat = model_client.chat
    original_save = checkpoint_store.save_checkpoint
    original_db = checkpoint_store.DB_FILE
    config.LOOP_MODE = "direct"
    calls = {"save": 0}

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
        if on_delta:
            on_delta("完成")
        return {
            "text": "完成",
            "tool_calls": [],
            "tokens": 3,
            "seconds": 0.1,
        }

    model_client.chat = fake_chat
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoint.db"
        try:
            first = agent_loop.run(
                "看看那份",
                verbose=False,
                session_id="session-ledger-retry",
            )
            assert first["stopped_by"] == "ask_user"

            def conflict_once(state, *, expected_state_version=None):
                calls["save"] += 1
                if calls["save"] == 1:
                    raise checkpoint_store.CheckpointConflictError(
                        state.run_id,
                        int(expected_state_version or 0),
                        state.state_version + 1,
                    )
                return original_save(
                    state, expected_state_version=expected_state_version
                )

            checkpoint_store.save_checkpoint = conflict_once
            second = agent_loop.run(
                "看看那份",
                resume_answer="计划.md",
                verbose=False,
                session_id="session-ledger-retry",
                resume_run_id=first["run_id"],
            )

            assert second["stopped_by"] == "done"
            assert calls["save"] >= 3
            assert any(
                item["status"] == "reloaded"
                for item in second["tool_trace"]
                if item["action"] == "checkpoint"
            )
            restored = checkpoint_store.load_checkpoint(first["run_id"])
            assert restored is not None
            assert restored.status == "completed"
        finally:
            checkpoint_store.save_checkpoint = original_save
            model_client.chat = original_chat
            config.LOOP_MODE = original_mode
            checkpoint_store.DB_FILE = original_db


def test_agent_tool_events_share_action_id():
    original_mode = config.LOOP_MODE
    original_chat = model_client.chat
    import tools
    original_run_tool = tools.run_tool
    config.LOOP_MODE = "react"
    calls = {"count": 0}

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return {
                "text": "",
                "tool_calls": [{
                    "id": "call-linked",
                    "type": "function",
                        "function": {"name": "read_file", "arguments": '{"path": "a.md"}'},
                }],
                "tokens": 3,
                "seconds": 0.1,
            }
        return {"text": "完成", "tool_calls": [], "tokens": 3, "seconds": 0.1}

    model_client.chat = fake_chat
    tools.run_tool = lambda name, args: "正文"
    try:
        outcome = agent_loop.run("读取笔记", verbose=False, tool_policy="legacy")
    finally:
        tools.run_tool = original_run_tool
        model_client.chat = original_chat
        config.LOOP_MODE = original_mode

    action = next(
        event for event in outcome["run_events"]
        if event["type"] == "action_requested"
        and event["payload"].get("legacy_type") == "tool_start"
    )
    observation = next(
        event for event in outcome["run_events"]
        if event["type"] == "observation_received"
    )
    assert action["action_id"] == observation["action_id"] == "call-linked"
    progress = next(
        event for event in outcome["run_events"]
        if event["type"] == "progress_evaluated"
    )
    decision = next(
        event for event in outcome["run_events"]
        if event["type"] == "loop_decision"
    )
    assert progress["action_id"] == decision["action_id"] == "call-linked"
    assert progress["payload"]["classification"] == "progress"
    assert progress["payload"]["budget_snapshot"]["tokens"] >= 3
    assert decision["payload"]["budget_snapshot"]["reason"] is None
    assert decision["payload"]["decision"] == "continue"


def test_tracer_persists_standard_events_in_sequence():
    sink = EventSink(run_id="run-trace", trace_id="trace-events")
    sink.emit("run_started", question="测试")
    sink.emit("run_finished", stopped_by="done")
    outcome = {
        "trace_id": "trace-events",
        "rounds": 1,
        "stopped_by": "done",
        "tokens": 2,
        "seconds": 0.1,
        "queue_wait_seconds": 0.123,
        "answer": "完成",
        "tool_trace": [],
        "run_events": [event.to_dict() for event in sink.events()],
    }

    original_db = tracer.DB_FILE
    with TemporaryDirectory() as temp_dir:
        tracer.DB_FILE = Path(temp_dir) / "trace.db"
        try:
            tracer.record_trace("session-1", "测试", outcome)
            saved = tracer.get_trace("trace-events")
        finally:
            tracer.DB_FILE = original_db

    assert [event["event"] for event in saved["events"]] == [
        "run_started", "run_finished"
    ]
    assert [event["sequence"] for event in saved["events"]] == [1, 2]
    assert saved["queue_wait_seconds"] == 0.123


def test_tracer_persists_context_section_summary_without_memory_content():
    outcome = {
        "trace_id": "trace-context",
        "rounds": 1,
        "stopped_by": "done",
        "tokens": 8,
        "seconds": 0.1,
        "answer": "完成",
        "tool_trace": [],
        "context_packs": [{
            "stage": "direct",
            "total_estimated_tokens": 120,
            "output_reserve": 32,
            "compression_actions": [],
            "policy": {
                "total_budget": 300,
                "effective_limit": 280,
                "input_budget": 248,
                "output_reserve": 32,
                "safety_margin": 20,
                "pressure": "normal",
            },
            "validation": {"valid": True, "errors": [], "warnings": []},
            "sections": [
                {
                    "name": "system",
                    "messages": [{"role": "system", "content": "规则"}],
                    "estimated_tokens": 20,
                    "original_tokens": 20,
                    "truncated": False,
                },
                {
                    "name": "memory",
                    "messages": [{
                        "role": "user",
                        "content": "已审核长期记忆：用户要求使用简洁中文",
                    }],
                    "estimated_tokens": 18,
                    "original_tokens": 18,
                    "truncated": False,
                },
                ],
        }],
    }

    original_db = tracer.DB_FILE
    with TemporaryDirectory() as temp_dir:
        tracer.DB_FILE = Path(temp_dir) / "trace.db"
        try:
            tracer.record_trace("session-1", "测试", outcome)
            saved = tracer.get_trace("trace-context")
        finally:
            tracer.DB_FILE = original_db

    assert saved["context_packs"][0]["stage"] == "direct"
    memory = next(
        section for section in saved["context_packs"][0]["sections"]
        if section["name"] == "memory"
    )
    assert memory["estimated_tokens"] == 18
    assert memory["message_count"] == 1
    assert saved["context_packs"][0]["policy"]["effective_limit"] == 280
    assert saved["context_packs"][0]["validation"]["valid"] is True
    assert "简洁中文" not in str(saved["context_packs"])


def test_tracer_stats_support_standard_tool_events():
    sink = EventSink(run_id="run-stats", trace_id="trace-stats")
    sink.accept_legacy({
        "type": "tool_start", "name": "read_note",
        "args": {"path": "missing.md"}, "action_id": "call-stats",
    })
    sink.accept_legacy({
        "type": "tool_result", "name": "read_note",
        "preview": "[工具执行失败] 文件不存在", "action_id": "call-stats",
        "ok": False, "error_kind": "not_found",
    })
    outcome = {
        "trace_id": "trace-stats", "rounds": 1, "stopped_by": "done",
        "tokens": 2, "seconds": 0.1, "answer": "完成", "tool_trace": [],
        "run_events": [event.to_dict() for event in sink.events()],
    }

    original_db = tracer.DB_FILE
    with TemporaryDirectory() as temp_dir:
        tracer.DB_FILE = Path(temp_dir) / "trace.db"
        try:
            tracer.record_trace("session-1", "测试", outcome)
            stats = tracer.stats(days=1)
        finally:
            tracer.DB_FILE = original_db

    assert stats["tool_calls"] == [{"tool": "read_note", "calls": 1}]
    assert stats["failed_tool_calls"] == 1


def test_tracer_stats_exposes_percentiles_stage_slices_and_parallel_critical_path():
    def make_outcome(trace_id, seconds, *, parallel=False):
        sink = EventSink(run_id=trace_id, trace_id=trace_id)
        sink.accept_legacy({
            "type": "model_call", "stage": "plan",
            "tokens": 4, "duration_seconds": 0.1,
        })
        for index, duration in enumerate(([0.4, 0.1] if parallel else [0.2])):
            sink.accept_legacy({
                "type": "tool_start", "name": "read_note",
                "action_id": f"call-{trace_id}-{index}",
                "operation_id": f"op-{trace_id}-{index}",
                "parallel": parallel,
            })
            sink.accept_legacy({
                "type": "tool_result", "name": "read_note",
                "action_id": f"call-{trace_id}-{index}",
                "operation_id": f"op-{trace_id}-{index}",
                "parallel": parallel, "duration_seconds": duration,
            })
        return {
            "trace_id": trace_id, "rounds": 1, "stopped_by": "done",
            "tokens": 4, "seconds": seconds, "queue_wait_seconds": 0.03,
            "answer": "完成", "tool_trace": [],
            "context_packs": [{"stage": "plan", "context_build_seconds": 0.05}],
            "run_events": [event.to_dict() for event in sink.events()],
        }

    original_db = tracer.DB_FILE
    with TemporaryDirectory() as temp_dir:
        tracer.DB_FILE = Path(temp_dir) / "trace.db"
        try:
            tracer.record_trace("session-1", "测试", make_outcome("trace-p50", 0.1))
            tracer.record_trace("session-1", "测试", make_outcome("trace-p95", 0.2))
            tracer.record_trace(
                "session-1", "并行测试", make_outcome("trace-p99", 0.4, parallel=True)
            )
            stats = tracer.stats(days=1)
        finally:
            tracer.DB_FILE = original_db

    assert stats["latency"]["e2e_seconds"] == {
        "samples": 3, "p50": 0.2, "p95": 0.4, "p99": 0.4, "mean": 0.233333,
    }
    assert stats["latency"]["queue_wait_seconds"]["samples"] == 3
    assert stats["latency"]["context_seconds"]["p50"] == 0.05
    assert stats["stage_latency"]["model"]["plan"]["samples"] == 3
    assert stats["stage_latency"]["context"]["samples"] == 3
    assert stats["stage_latency"]["tool"]["read_note"]["samples"] == 4
    assert stats["latency"]["critical_path_seconds"]["p99"] == 0.55


def test_tracer_stats_group_loop_stability_signals():
    sink = EventSink(run_id="run-loop-stats", trace_id="trace-loop-stats")
    sink.emit(
        "progress_evaluated",
        action_id="call-loop",
        classification="no_progress",
        decision="replan",
        streak=2,
    )
    sink.emit(
        "loop_decision",
        action_id="call-loop",
        classification="no_progress",
        decision="replan",
        reason="没有新的证据",
    )
    outcome = {
        "trace_id": "trace-loop-stats", "rounds": 1,
        "stopped_by": "loop_replan", "tokens": 2, "seconds": 0.1,
        "answer": "已停止当前路径", "tool_trace": [],
        "run_events": [event.to_dict() for event in sink.events()],
    }

    original_db = tracer.DB_FILE
    with TemporaryDirectory() as temp_dir:
        tracer.DB_FILE = Path(temp_dir) / "trace.db"
        try:
            tracer.record_trace("session-1", "循环测试", outcome)
            saved = tracer.get_trace("trace-loop-stats")
            stats = tracer.stats(days=1)
        finally:
            tracer.DB_FILE = original_db

    assert stats["progress_classifications"] == [{"classification": "no_progress", "times": 1}]
    assert stats["loop_decisions"] == [{"decision": "replan", "times": 1}]
    assert saved["events"][0]["classification"] == "no_progress"
    assert saved["events"][1]["decision"] == "replan"


def test_tracer_persists_progress_streak_as_structured_field():
    sink = EventSink(run_id="run-streak", trace_id="trace-streak")
    sink.emit(
        "progress_evaluated",
        action_id="call-streak",
        classification="no_progress",
        decision="replan",
        streak=3,
    )
    outcome = {
        "trace_id": "trace-streak", "rounds": 1,
        "stopped_by": "loop_replan", "tokens": 1, "seconds": 0.1,
        "answer": "停止当前路径", "tool_trace": [],
        "run_events": [event.to_dict() for event in sink.events()],
    }

    original_db = tracer.DB_FILE
    with TemporaryDirectory() as temp_dir:
        tracer.DB_FILE = Path(temp_dir) / "trace.db"
        try:
            tracer.record_trace("session-1", "循环测试", outcome)
            saved = tracer.get_trace("trace-streak")
        finally:
            tracer.DB_FILE = original_db

    assert saved["events"][0]["streak"] == 3


def test_tracer_owner_filters_reads_and_all_stats_slices():
    def make_outcome(trace_id, tool_name):
        sink = EventSink(run_id=trace_id, trace_id=trace_id)
        sink.accept_legacy({
            "type": "model_call", "stage": "execute",
            "tokens": 4, "duration_seconds": 0.2,
        })
        sink.accept_legacy({
            "type": "tool_start", "name": tool_name,
            "action_id": f"call-{trace_id}",
        })
        sink.accept_legacy({
            "type": "tool_result", "name": tool_name,
            "action_id": f"call-{trace_id}", "duration_seconds": 0.3,
        })
        return {
            "trace_id": trace_id, "rounds": 1, "stopped_by": "done",
            "tokens": 4, "seconds": 0.5, "answer": "完成", "tool_trace": [],
            "run_events": [event.to_dict() for event in sink.events()],
        }

    original_db = tracer.DB_FILE
    with TemporaryDirectory() as temp_dir:
        tracer.DB_FILE = Path(temp_dir) / "trace.db"
        try:
            tracer.record_trace(
                "session-alice", "Alice", make_outcome("trace-alice", "read_note"),
                owner="alice",
            )
            tracer.record_trace(
                "session-bob", "Bob", make_outcome("trace-bob", "write_note"),
                owner="bob",
            )
            alice_traces = tracer.list_traces(owner="alice")
            alice_stats = tracer.stats(days=1, owner="alice")
            cross_owner_trace = tracer.get_trace("trace-bob", owner="alice")
        finally:
            tracer.DB_FILE = original_db

    assert [item["id"] for item in alice_traces] == ["trace-alice"]
    assert cross_owner_trace is None
    assert alice_stats["summary"]["requests"] == 1
    assert alice_stats["tool_calls"] == [{"tool": "read_note", "calls": 1}]
    assert alice_stats["latency"]["model_seconds"]["samples"] == 1
    assert alice_stats["latency"]["tool_seconds"]["samples"] == 1


def test_tracer_owner_falls_back_to_session_owner_for_legacy_trace():
    original_db = tracer.DB_FILE
    with TemporaryDirectory() as temp_dir:
        tracer.DB_FILE = Path(temp_dir) / "trace.db"
        try:
            conn = sqlite3.connect(str(tracer.DB_FILE))
            try:
                conn.execute(
                    "CREATE TABLE sessions (id TEXT PRIMARY KEY, owner TEXT)"
                )
                conn.execute(
                    "INSERT INTO sessions (id, owner) VALUES (?, ?)",
                    ("legacy-session", "alice"),
                )
                conn.commit()
            finally:
                conn.close()
            tracer.record_trace(
                "legacy-session", "旧数据", {
                    "trace_id": "trace-legacy", "rounds": 1,
                    "stopped_by": "done", "tokens": 1, "seconds": 0.1,
                    "answer": "完成", "tool_trace": [],
                },
            )
            assert tracer.get_trace("trace-legacy", owner="alice") is not None
            assert tracer.get_trace("trace-legacy", owner="bob") is None
            assert tracer.stats(days=1, owner="alice")["summary"]["requests"] == 1
            assert tracer.stats(days=1, owner="bob")["summary"]["requests"] == 0
        finally:
            tracer.DB_FILE = original_db


def test_tracer_retention_classifies_and_cleans_without_orphan_events():
    def make_outcome(trace_id, *, stopped_by="done", seconds=0.1, **extra):
        return {
            "trace_id": trace_id, "rounds": 1, "stopped_by": stopped_by,
            "tokens": 1, "seconds": seconds, "answer": "完成",
            "tool_trace": [], **extra,
        }

    original_db = tracer.DB_FILE
    with TemporaryDirectory() as temp_dir:
        tracer.DB_FILE = Path(temp_dir) / "trace.db"
        try:
            tracer.record_trace("s-normal", "普通", make_outcome("t-normal"))
            tracer.record_trace(
                "s-error", "错误", make_outcome("t-error", stopped_by="error")
            )
            tracer.record_trace(
                "s-slow", "慢", make_outcome("t-slow", seconds=31.0)
            )
            tracer.record_trace(
                "s-important", "重要",
                make_outcome("t-important", retention_class="important"),
            )
            tracer.record_trace(
                "s-sampled", "采样", make_outcome("t-sampled", sampled=False)
            )

            assert tracer.get_trace("t-normal")["retention_class"] == "normal"
            assert tracer.get_trace("t-error")["retention_class"] == "error"
            assert tracer.get_trace("t-slow")["retention_class"] == "slow"
            assert tracer.get_trace("t-important")["retention_class"] == "important"
            assert tracer.get_trace("t-sampled")["sampled"] == 0

            conn = sqlite3.connect(str(tracer.DB_FILE))
            try:
                for trace_id, age_days in (
                    ("t-normal", 31), ("t-error", 31),
                    ("t-slow", 61), ("t-important", 91),
                ):
                    created_at = (datetime.now() - timedelta(days=age_days)).strftime(
                        "%Y-%m-%d %H:%M:%S"
                    )
                    conn.execute(
                        "UPDATE traces SET created_at = ? WHERE id = ?",
                        (created_at, trace_id),
                    )
                conn.execute(
                    "INSERT INTO trace_events (trace_id, event, created_at) "
                    "VALUES (?, ?, ?)",
                    ("orphan-trace", "orphan", "2000-01-01 00:00:00"),
                )
                conn.commit()
            finally:
                conn.close()

            deleted = tracer.cleanup_old(
                days=30, error_days=60, slow_days=60, important_days=90
            )
            conn = sqlite3.connect(str(tracer.DB_FILE))
            try:
                remaining = {
                    row[0] for row in conn.execute("SELECT id FROM traces")
                }
                orphan_count = conn.execute(
                    "SELECT COUNT(*) FROM trace_events "
                    "WHERE trace_id = 'orphan-trace'"
                ).fetchone()[0]
            finally:
                conn.close()
        finally:
            tracer.DB_FILE = original_db

    assert deleted == 3
    assert remaining == {"t-error", "t-sampled"}
    assert orphan_count == 0


if __name__ == "__main__":
    test_sequence_is_monotonic()
    test_legacy_callback_receives_compatible_event()
    test_callback_failure_does_not_drop_standard_event()
    test_event_metadata_is_kept_in_envelope()
    test_legacy_tool_pair_keeps_action_identity()
    test_agent_run_exposes_standard_events_and_keeps_legacy_stream()
    test_agent_run_survives_broken_emit_callback()
    test_agent_tool_events_share_action_id()
    test_tracer_persists_standard_events_in_sequence()
    test_tracer_stats_support_standard_tool_events()
    test_tracer_persists_progress_streak_as_structured_field()
    test_tracer_owner_filters_reads_and_all_stats_slices()
    test_tracer_owner_falls_back_to_session_owner_for_legacy_trace()
    test_tracer_retention_classifies_and_cleans_without_orphan_events()
    print("15 passed")
