"""Enterprise hardening regression checks (config precedence, PROJECT_DIR, X-Request-ID)."""

from fastapi.testclient import TestClient

import config
import main


def test_project_dir_points_to_repo_root():
    assert (config.PROJECT_DIR / "pyproject.toml").is_file()
    assert (config.PROJECT_DIR / "src" / "config.py").is_file()
    assert (config.PROJECT_DIR / "notes").is_dir()


def test_env_var_overrides_dotenv(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("SAMPLE_KEY=from_file\n", encoding="utf-8")
    monkeypatch.setattr(config, "_env", {"SAMPLE_KEY": "from_file"})
    assert config._get("SAMPLE_KEY", "default") == "from_file"

    monkeypatch.setenv("SAMPLE_KEY", "from_env")
    assert config._get("SAMPLE_KEY", "default") == "from_env"


def test_env_default_when_missing(monkeypatch):
    monkeypatch.delenv("DEFINITELY_MISSING_SPARK_KEY", raising=False)
    monkeypatch.setattr(config, "_env", {})
    assert config._get("DEFINITELY_MISSING_SPARK_KEY", "fallback") == "fallback"


def test_rag_embed_model_dir_is_relative_by_default():
    assert not config.RAG_EMBED_MODEL_DIR.startswith(("E:\\", "C:\\", "D:\\"))


def test_health_generates_request_id():
    client = TestClient(main.app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    req_id = resp.headers.get("X-Request-ID")
    assert req_id and len(req_id) >= 8


def test_health_propagates_incoming_request_id():
    client = TestClient(main.app)
    resp = client.get("/health", headers={"X-Request-ID": "trace-abc-123"})
    assert resp.status_code == 200
    assert resp.headers.get("X-Request-ID") == "trace-abc-123"
