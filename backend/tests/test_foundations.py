from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from backend.adapters.db.engine import make_engine, migrations_current, run_migrations
from backend.adapters.db.models import Setting
from backend.api.app import create_app
from backend.config import AuthMode, Mode, Settings, apply_overrides
from backend.startup import UnsafeBindError, check_bind, check_disk_space, ensure_data_dirs


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, findoc_data_dir=tmp_path / "data")  # type: ignore[call-arg]


@pytest.fixture
def client(settings: Settings, tmp_path: Path) -> TestClient:
    app = create_app(settings, frontend_dist=tmp_path / "no-dist")
    with TestClient(app) as c:
        yield c  # type: ignore[misc]


def test_defaults_match_spec(settings: Settings) -> None:
    assert settings.findoc_mode is Mode.DEMO
    assert settings.findoc_auth is AuthMode.OFF
    assert settings.findoc_bind == "127.0.0.1"
    assert settings.monthly_spend_cap_inr == 200
    assert settings.retention_days == 90
    assert (settings.max_file_mb, settings.max_pages) == (20, 10)
    assert settings.review_confidence == 0.85


def test_env_overrides_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FINDOC_MODE", "private_real")
    monkeypatch.setenv("RETENTION_DAYS", "0")
    s = Settings(_env_file=None, findoc_data_dir=tmp_path)  # type: ignore[call-arg]
    assert s.findoc_mode is Mode.PRIVATE_REAL
    assert s.retention_days == 0


def test_db_overrides_env_but_never_api_keys(settings: Settings) -> None:
    out = apply_overrides(
        settings, {"findoc_mode": "real_paid", "gemini_api_key": "x", "findoc_bind": "0.0.0.0"}
    )
    assert out.findoc_mode is Mode.REAL_PAID
    assert out.gemini_api_key is None
    assert out.findoc_bind == "127.0.0.1"


def test_bind_to_network_without_auth_is_refused(tmp_path: Path) -> None:
    s = Settings(_env_file=None, findoc_data_dir=tmp_path, findoc_bind="0.0.0.0")  # type: ignore[call-arg]
    with pytest.raises(UnsafeBindError):
        check_bind(s)
    with pytest.raises(UnsafeBindError):
        create_app(s)
    s_auth = s.model_copy(update={"findoc_auth": AuthMode.ON})
    assert check_bind(s_auth).result == "warn"


def test_container_listens_on_all_interfaces_only_inside_container(settings: Settings) -> None:
    assert settings.listen_host == "127.0.0.1"
    assert settings.model_copy(update={"findoc_in_container": True}).listen_host == "0.0.0.0"


def test_migrations_create_tables_and_wal(settings: Settings) -> None:
    ensure_data_dirs(settings)
    run_migrations(settings.db_url)
    engine = make_engine(settings.db_url)
    tables = set(inspect(engine).get_table_names())
    assert {"settings", "audit_log", "alembic_version"} <= tables
    assert migrations_current(engine, settings.db_url)
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
    engine.dispose()


def test_data_dir_layout(settings: Settings) -> None:
    ensure_data_dirs(settings)
    for name in ("files", "cache", "logs", "exports"):
        assert (settings.findoc_data_dir / name).is_dir()


def test_low_disk_warns(settings: Settings) -> None:
    ensure_data_dirs(settings)
    huge = settings.model_copy(update={"min_free_disk_mb": 10**12})
    assert check_disk_space(huge).result == "warn"


def test_health(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_status_reports_mode_and_checks(client: TestClient) -> None:
    body = client.get("/api/status").json()
    assert body["mode"] == "demo"
    assert body["banner"] == "DEMO MODE"
    names = {c["name"] for c in body["checks"]}
    assert names == {"bind", "data_dir", "disk", "migrations", "ai", "rules", "masking"}
    assert all(c["result"] != "fail" for c in body["checks"])


def test_status_uses_settings_table_override(client: TestClient) -> None:
    sessions = client.app.state.sessions  # type: ignore[attr-defined]
    with sessions() as s:
        s.add(Setting(key="findoc_mode", value="private_real"))
        s.commit()
    body = client.get("/api/status").json()
    assert body["mode"] == "private_real"
    assert body["banner"] == "REAL DATA MODE"


def test_spa_fallback_and_api_404(settings: Settings, tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>FinDoc</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    with TestClient(create_app(settings, frontend_dist=dist)) as c:
        assert "FinDoc" in c.get("/reports").text
        assert c.get("/assets/app.js").text == "console.log(1)"
        assert c.get("/api/nope").status_code == 404
        assert "FinDoc" in c.get("/../../etc/passwd").text


def test_env_example_has_no_secrets() -> None:
    """.env.example is public: every key/secret line must be empty."""
    example = Path(__file__).resolve().parents[2] / ".env.example"
    for line in example.read_text().splitlines():
        name, _, value = line.partition("=")
        if any(word in name for word in ("KEY", "SECRET", "TOKEN", "PASSWORD")):
            assert value.strip() == "", f"{name} must be empty in .env.example; put it in .env"


def test_missing_masking_model_is_reported_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util

    from backend.startup import MASKING_MODEL, check_masking_model

    assert check_masking_model().result == "pass"
    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *a: None if name == MASKING_MODEL else real(name, *a),
    )
    result = check_masking_model()
    assert result.result == "fail" and "troubleshooting" in result.message
