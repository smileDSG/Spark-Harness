import shutil

import main
import tools
import workroot_store
from contracts import Capability, ToolAction, ToolSpec
from tool_runtime import ToolRuntime
from fastapi import HTTPException


def _fixture_root():
    root = tools.PROJECT_DIR / "test-output-workroot"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir()
    return root


class _ReadRegistry:
    def resolve(self, name, policy=None, skill=None):
        if name != "read_file":
            return None
        return Capability(
            spec=ToolSpec(
                name="read_file", required=["path"],
                parameters={"path": {"type": "string"}},
            ),
            kind="read", risk="low", approval="auto", timeout_seconds=5,
            max_output_tokens=100, idempotent=True,
        )


def test_work_roots_are_stored_per_user_and_resolve_independently(monkeypatch):
    root = _fixture_root()
    access_root = root / "projects"
    first = access_root / "first"
    second = access_root / "second"
    first.mkdir(parents=True)
    second.mkdir()
    monkeypatch.setattr(tools, "ACCESS_ROOTS", [access_root])
    monkeypatch.setattr(workroot_store, "DB_FILE", root / "workroots.db")

    try:
        workroot_store.set("alice", tools.access_rel(first))
        workroot_store.set("bob", tools.access_rel(second))

        assert main._user_work_root({"username": "alice"}) == first
        assert main._user_work_root({"username": "bob"}) == second
        assert workroot_store.get("alice") != workroot_store.get("bob")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_runtime_worker_inherits_selected_work_root(monkeypatch):
    root = _fixture_root()
    access_root = root / "projects"
    project = access_root / "selected"
    project.mkdir(parents=True)
    (project / "inside.md").write_text("inside", encoding="utf-8")
    monkeypatch.setattr(tools, "ACCESS_ROOTS", [access_root])

    runtime = ToolRuntime(registry=_ReadRegistry(), executor=tools.run_tool)
    try:
        with tools.use_work_dir(project):
            result = runtime.execute(
                ToolAction(id="read-selected", name="read_file", args={"path": "inside.md"})
            )

        assert result.status == "executed"
        assert "inside" in result.result
        assert tools.get_work_dir() == tools.NOTES_ROOT
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_preview_token_is_limited_to_selected_root_and_static_assets():
    root = _fixture_root()
    project = root / "project"
    project.mkdir()
    (project / "index.html").write_text("<h1>preview</h1>", encoding="utf-8")
    (project / "app.js").write_text("console.log('ok')", encoding="utf-8")
    (project / ".env").write_text("SECRET=hidden", encoding="utf-8")
    outside = root / "secret.txt"
    outside.write_text("outside", encoding="utf-8")
    token = main._issue_preview_token("alice", project)

    try:
        assert main._resolve_preview_asset(token).name == "index.html"
        assert main._resolve_preview_asset(token, "app.js").name == "app.js"
        for path in ("../secret.txt", ".env", "secret.txt"):
            try:
                main._resolve_preview_asset(token, path)
            except HTTPException as err:
                assert err.status_code == 404
            else:
                raise AssertionError(f"preview exposed {path}")
    finally:
        with main._preview_lock:
            main._preview_scopes.pop(token, None)
        shutil.rmtree(root, ignore_errors=True)


def test_preview_rewrites_root_relative_vite_assets():
    prefix = "/preview/token/"
    markup = '<script type="module" src="/assets/app.js"></script>'
    css = "body{background:url('/assets/bg.png')}@import \"/assets/theme.css\";"

    rewritten_markup = main._PreviewMarkupRewriter(prefix).rewrite(markup)
    rewritten_css = main._rewrite_preview_css(css, prefix)

    assert 'src="/preview/token/assets/app.js"' in rewritten_markup
    assert "/preview/token/assets/bg.png" in rewritten_css
    assert "/preview/token/assets/theme.css" in rewritten_css


def test_preview_prefers_built_site_inside_selected_project(monkeypatch):
    root = _fixture_root()
    access_root = root / "projects"
    project = access_root / "app"
    dist = project / "dist"
    dist.mkdir(parents=True)
    (project / "index.html").write_text("source", encoding="utf-8")
    (dist / "index.html").write_text("built", encoding="utf-8")
    monkeypatch.setattr(tools, "ACCESS_ROOTS", [access_root])
    monkeypatch.setattr(workroot_store, "DB_FILE", root / "workroots.db")
    workroot_store.set("alice", tools.access_rel(project))

    try:
        result = main.create_project_preview({"username": "alice"})
        token = result["path"].split("/")[2]
        assert main._resolve_preview_asset(token).parent == dist
    finally:
        token = locals().get("token")
        if token:
            with main._preview_lock:
                main._preview_scopes.pop(token, None)
        shutil.rmtree(root, ignore_errors=True)
