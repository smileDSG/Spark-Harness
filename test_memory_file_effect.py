"""Verified file evidence to owner-scoped project memory."""

import checkpoint_store
import memory_store
import memory_writer
import tools
import agent_loop
import config
import model_client
from contracts import ModeDecision, RunState


def _state(effect):
    return RunState(
        run_id="run-file", session_id="session-a", goal="创建笔记",
        mode_decision=ModeDecision(mode="react"),
        context_snapshot={"file_effects": [{**effect, "action_id": "call-file"}]},
    )


def test_project_file_memory_requires_current_verified_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "WORK_DIR", tmp_path)
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    assert tools.run_tool("write_note", {"title": "计划", "content": "第一版"}).startswith("已新建")
    effect = tools.file_effect("write_note", {"title": "计划"}, str(tmp_path))
    assert effect["relative_path"] == "计划.md"
    assert len(effect["sha256"]) == 64
    assert tools.file_effect("read_file", {"path": "计划.md"}, str(tmp_path)) is None

    items = memory_writer.extract(
        owner_id="alice", session_id="session-a", run_id="run-file",
        user_text="创建笔记", stopped_by="done", task_state=_state(effect),
    )
    assert len(items) == 1
    item = items[0]
    assert item.scope == "project" and item.scope_id == effect["work_root"]
    assert item.source_ref.startswith("run:run-file:tool:call-file:sha256:")
    assert item.metadata["file_sha256"] == effect["sha256"]
    candidate_id = memory_store.propose(item)
    assert memory_store.search("alice", "计划", scope="project", scope_id=item.scope_id) == []
    approved = memory_store.review("alice", candidate_id, approve=True)
    assert approved.source_ref == item.source_ref
    assert approved in agent_loop._recall_memories(
        "alice", "session-b", "计划", project_scope_id=item.scope_id,
    )
    assert agent_loop._recall_memories(
        "alice", "session-b", "计划", project_scope_id="other-project",
    ) == []
    assert agent_loop._recall_memories(
        "bob", "session-b", "计划", project_scope_id=item.scope_id,
    ) == []

    (tmp_path / "计划.md").write_text("第二版", encoding="utf-8")
    assert not memory_writer.file_memory_is_current(approved)
    assert agent_loop._recall_memories(
        "alice", "session-b", "计划", project_scope_id=item.scope_id,
    ) == []


def test_failed_replayed_or_forged_tool_trace_cannot_create_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "WORK_DIR", tmp_path)
    (tmp_path / "log.md").write_text("内容", encoding="utf-8")
    effect = tools.file_effect("append_file", {"path": "log.md"}, str(tmp_path))
    base = dict(owner_id="alice", session_id="s", run_id="r",
                user_text="查看文件", stopped_by="done")
    for trace in (
        {"action": "tool", "ok": False, "file_effect": effect, "action_id": "a"},
        {"action": "tool", "ok": True, "status": "checkpoint_replay",
         "file_effect": effect, "action_id": "a"},
        {"action": "tool", "ok": True,
         "file_effect": {**effect, "sha256": "0" * 64}, "action_id": "a"},
    ):
        assert memory_writer.extract(tool_trace=[trace], **base) == []
    assert memory_writer.extract(task_state=_state(effect),
                                 stopped_by="ask_user", **{k: v for k, v in base.items()
                                                             if k != "stopped_by"}) == []


def test_file_evidence_survives_checkpoint_without_tool_output(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "WORK_DIR", tmp_path)
    monkeypatch.setattr(checkpoint_store, "DB_FILE", tmp_path / "checkpoint.db")
    (tmp_path / "log.md").write_text("内容", encoding="utf-8")
    effect = tools.file_effect("append_file", {"path": "log.md"}, str(tmp_path))
    checkpoint_store.save_checkpoint(_state(effect))
    restored = checkpoint_store.load_checkpoint("run-file")
    assert memory_writer.extract(
        owner_id="alice", session_id="session-a", run_id="run-file",
        user_text="完成", stopped_by="done", task_state=restored,
    )[0].metadata["file_sha256"] == effect["sha256"]


def test_real_loop_write_effect_is_reviewed_before_next_session(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "WORK_DIR", tmp_path)
    monkeypatch.setattr(memory_store, "DB_FILE", tmp_path / "memory.db")
    monkeypatch.setattr(checkpoint_store, "DB_FILE", tmp_path / "runs.db")
    monkeypatch.setattr(config, "REFLEXION_ON", False)
    monkeypatch.setattr(config, "LOOP_MODE", "react")
    prompts = []

    def write_chat(messages, *, on_delta=None, **kwargs):
        if not any(message.get("role") == "tool" for message in messages):
            return {"text": "", "tokens": 2, "seconds": 0.01, "tool_calls": [{
                "id": "write-once", "function": {"name": "write_note", "arguments": (
                    '{"title":"计划","content":"第一版"}'
                )},
            }]}
        return {"text": "笔记已创建", "tokens": 2, "seconds": 0.01, "tool_calls": []}

    monkeypatch.setattr(model_client, "chat", write_chat)
    outcome = agent_loop.run(
        "请新建一条笔记，标题为计划，内容为第一版", verbose=False,
        owner_id="alice", session_id="write-session",
    )
    assert outcome["stopped_by"] == "done"
    assert len(outcome["memory_candidate_ids"]) == 1
    checkpoint = checkpoint_store.load_checkpoint(outcome["run_id"])
    assert checkpoint.context_snapshot["file_effects"][0]["action_id"] == "write-once"
    assert memory_store.search("alice", "计划", scope="project",
                               scope_id=tools.WORK_DIR.resolve().as_posix().casefold()) == []
    approved = memory_store.review("alice", outcome["memory_candidate_ids"][0], approve=True)

    def answer_chat(messages, *, on_delta=None, **kwargs):
        prompts.append("\n".join(str(message.get("content") or "") for message in messages))
        return {"text": "在计划.md", "tokens": 2, "seconds": 0.01, "tool_calls": []}

    monkeypatch.setattr(model_client, "chat", answer_chat)
    agent_loop.run("计划笔记在哪里？", verbose=False,
                   owner_id="alice", session_id="other-session")
    assert approved.content in prompts[-1]
