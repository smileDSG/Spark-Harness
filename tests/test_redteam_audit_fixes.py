"""红队审计 6 项核心缺陷与边界加固回归测试（全离线，零模型/零网络）。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

import auth_store
import automations
import config
import contracts
import errors
import main
import rag
import run_event_buffer
import skill_store
import tool_runtime
import tools
from rag import embedder


def _setup_auth(tmp_path: Path, monkeypatch, invite_spec: str = "AUDIT-CODE:5:test"):
    monkeypatch.setattr(auth_store, "DB_FILE", tmp_path / "auth.db")
    monkeypatch.setattr(auth_store, "_inited", False)
    monkeypatch.setattr(config, "BOOTSTRAP_INVITE_CODES", invite_spec)
    auth_store.init_db(force=True)
    auth_store.sync_invite_codes(invite_spec)


def _register_user(client: TestClient, username: str, invite_code: str = "AUDIT-CODE") -> dict:
    resp = client.post(
        "/auth/register",
        json={"username": username, "password": "password123", "invite_code": invite_code},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_rag_search_survives_repeated_tool_runtime_threads(tmp_path, monkeypatch):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "arch.md").write_text("Spark-Harness 架构设计说明与检索链路", encoding="utf-8")
    db_path = tmp_path / "missing_subdir" / "rag.db"
    svc = rag.RetrievalService(root=str(notes), db_path=str(db_path))
    monkeypatch.setattr(rag.service, "_default_service", svc)
    try:
        rt = tool_runtime.ToolRuntime(policy="legacy")
        for idx in (1, 2):
            res = rt.execute(
                contracts.ToolAction(
                    id=f"q-{idx}", name="rag_search", args={"query": "Spark 架构"}
                )
            )
            assert res.status == "executed", res.result
            assert "Spark-Harness 架构设计说明" in res.result, res.result
    finally:
        svc.close()


def test_startup_seeds_bootstrap_invites_for_fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(auth_store, "DB_FILE", tmp_path / "fresh_auth.db")
    monkeypatch.setattr(auth_store, "_inited", False)
    monkeypatch.setattr(config, "BOOTSTRAP_INVITE_CODES", "FRESH-2027:3:init")
    monkeypatch.setattr(main.trace_store, "cleanup_old", lambda: None)
    monkeypatch.setattr(main.connector_manager, "load_all", lambda: {})
    monkeypatch.setattr(main.automations, "init_db", lambda: None)
    monkeypatch.setattr(main.automations.get_scheduler(), "start", lambda: None)

    main._cleanup_trace_retention()
    client = TestClient(main.app)
    resp = client.post(
        "/auth/register",
        json={"username": "firstuser", "password": "password123", "invite_code": "FRESH-2027"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["user"]["id"] == 1


def test_delete_automation_does_not_wipe_other_owners_runs(tmp_path, monkeypatch):
    _setup_auth(tmp_path, monkeypatch)
    monkeypatch.setattr(automations, "DB_FILE", tmp_path / "auto.db")
    automations.init_db()
    client = TestClient(main.app)
    _register_user(client, "alice")
    bob = _register_user(client, "bob")

    item = automations.create_automation("alice", "daily", "check notes", "every:60")
    automations.run_one_now(item, run_fn=lambda o, p, n: {"answer": "ok", "stopped_by": "done"})
    assert len(automations.list_runs(item["id"], "alice")) == 1

    resp = client.delete(
        f"/automations/{item['id']}",
        headers={"Authorization": f"Bearer {bob['token']}"},
    )
    assert resp.status_code == 404
    assert len(automations.list_runs(item["id"], "alice")) == 1


def test_stream_resume_rejects_cross_user_run_id(tmp_path, monkeypatch):
    _setup_auth(tmp_path, monkeypatch)
    client = TestClient(main.app)
    _register_user(client, "alice")
    bob = _register_user(client, "bob")

    run_id = "r_alice_owner_guard"
    buf = run_event_buffer.default_registry().get_or_create(run_id, owner="alice")
    buf.append({"type": "done", "answer": "private", "run_id": run_id, "seq": 1})
    buf.finish({"answer": "private"})
    try:
        resp = client.post(
            "/agent/stream",
            json={"text": "hi", "stream_run_id": run_id, "last_seq": 0},
            headers={"Authorization": f"Bearer {bob['token']}"},
        )
        assert resp.status_code == 410
        assert "private" not in resp.text
    finally:
        run_event_buffer.default_registry()._runs.pop(run_id, None)


def test_auth_invites_restricted_to_admin(tmp_path, monkeypatch):
    _setup_auth(tmp_path, monkeypatch)
    client = TestClient(main.app)
    admin = _register_user(client, "admin")
    member = _register_user(client, "member")

    ok = client.get("/auth/invites", headers={"Authorization": f"Bearer {admin['token']}"})
    assert ok.status_code == 200
    assert any(i["code"] == "AUDIT-CODE" for i in ok.json()["invites"])

    denied = client.get("/auth/invites", headers={"Authorization": f"Bearer {member['token']}"})
    assert denied.status_code == 403


def test_uninstall_skill_returns_ok_json(tmp_path, monkeypatch):
    _setup_auth(tmp_path, monkeypatch)
    skills_dir = tmp_path / "skills"
    demo = skills_dir / "audit-demo"
    demo.mkdir(parents=True)
    (demo / "SKILL.md").write_text(
        "---\nid: audit-demo\nname: Demo\ndescription: d\nallowed_tools:\n  - read_file\n---\nhi",
        encoding="utf-8",
    )
    monkeypatch.setattr(skill_store, "SKILLS_DIR", skills_dir)
    client = TestClient(main.app)
    user = _register_user(client, "alice")

    resp = client.delete(
        "/skills/audit-demo", headers={"Authorization": f"Bearer {user['token']}"}
    )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


def test_upload_over_limit_returns_413(tmp_path, monkeypatch):
    _setup_auth(tmp_path, monkeypatch)
    notes_root = tmp_path / "notes"
    notes_root.mkdir()
    monkeypatch.setattr(tools, "NOTES_ROOT", notes_root)
    monkeypatch.setattr(tools, "ACCESS_ROOTS", [notes_root])
    client = TestClient(main.app)
    user = _register_user(client, "alice")
    headers = {"Authorization": f"Bearer {user['token']}"}

    big_text = b"a" * (tools.MAX_FILE_BYTES + 1)
    r_note = client.post(
        "/api/notes/upload",
        data={"dir": ""},
        files={"file": ("big.md", big_text, "text/markdown")},
        headers=headers,
    )
    assert r_note.status_code == 413

    r_file = client.post(
        "/api/files/upload",
        data={"dir": notes_root.name},
        files={"file": ("big.md", big_text, "text/markdown")},
        headers=headers,
    )
    assert r_file.status_code == 413

    big_zip = b"z" * (skill_store.MAX_PACKAGE_BYTES + 1)
    r_skill = client.post(
        "/skills/install/upload",
        files={"file": ("big.zip", big_zip, "application/zip")},
        headers=headers,
    )
    assert r_skill.status_code == 413


def test_errors_shell_work_dir_and_embedder_path(tmp_path, monkeypatch):
    assert "E:\\Ollama" not in errors.msg_model_down()

    proj = tmp_path / "proj"
    sub = proj / "sandbox"
    other = proj / "secret"
    sub.mkdir(parents=True)
    other.mkdir(parents=True)
    monkeypatch.setattr(tools, "PROJECT_DIR", proj)
    monkeypatch.setattr(config, "SHELL_WORK_DIR", "sandbox")

    spec = importlib.util.spec_from_file_location(
        "_test_shell_conn",
        Path(__file__).resolve().parent.parent / "connectors" / "shell" / "connector.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    conn = mod.build({})
    denied = conn.call_tool("run", {"command": "echo hi", "cwd": "../secret"})
    assert not denied.ok and "超出允许范围" in denied.error

    monkeypatch.setattr(config, "PROJECT_DIR", tmp_path)
    monkeypatch.setattr(config, "RAG_EMBED_MODEL_DIR", "rel_models/bge")
    monkeypatch.setattr(embedder, "_ENGINE", None)
    assert embedder.available() is False
