from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.lan_security import LanSecuritySettings, SESSION_COOKIE_NAME, hash_pin, is_valid_pin_hash, verify_pin
from app.main import HEALTH_API_REVISION, create_app


def lan_settings(**overrides: object) -> LanSecuritySettings:
    values: dict[str, object] = {
        "enabled": True,
        "pin_hash": hash_pin("1234", iterations=100_000),
        "session_ttl_seconds": 60,
        "login_max_attempts": 2,
        "login_window_seconds": 60,
        "login_lockout_seconds": 60,
    }
    values.update(overrides)
    return LanSecuritySettings(**values)  # type: ignore[arg-type]


def test_default_mode_leaves_local_api_unprotected(tmp_path):
    database_url = f"sqlite:///{(tmp_path / 'catalog.sqlite3').as_posix()}"
    app = create_app(database_url)
    assert app.state.lan_mode_enabled is False
    with TestClient(app) as client:
        assert client.get("/api/generations").status_code == 200
        assert client.get("/api/auth/status").json() == {"required": False, "authenticated": True}


def test_health_exposes_a_stable_launcher_api_revision(tmp_path):
    database_url = f"sqlite:///{(tmp_path / 'catalog.sqlite3').as_posix()}"
    with TestClient(create_app(database_url)) as client:
        assert client.get("/api/health").json() == {
            "status": "ok", "service": "sirena", "api_revision": HEALTH_API_REVISION,
        }


def test_lan_mode_refuses_to_start_without_a_valid_verifier(tmp_path):
    database_url = f"sqlite:///{(tmp_path / 'catalog.sqlite3').as_posix()}"
    with pytest.raises(ValueError, match="LAN mode requires"):
        create_app(database_url, lan_security=lan_settings(pin_hash=None))
    with pytest.raises(ValueError, match="LAN mode requires"):
        create_app(database_url, lan_security=lan_settings(pin_hash="not-a-verifier"))


def test_lan_login_protects_reads_writes_and_streams(tmp_path):
    database_url = f"sqlite:///{(tmp_path / 'catalog.sqlite3').as_posix()}"
    app = create_app(database_url, lan_security=lan_settings())
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/auth/status").json() == {"required": True, "authenticated": False}
        assert client.get("/api/generations").status_code == 401
        assert client.post("/api/library-roots", json={"display_name": "blocked", "path": str(tmp_path)}).status_code == 401
        assert client.get("/api/generations/not-a-generation/stream").status_code == 401

        failed = client.post("/api/auth/login", json={"pin": "0000"})
        assert failed.status_code == 401
        assert SESSION_COOKIE_NAME not in failed.headers.get("set-cookie", "")

        logged_in = client.post("/api/auth/login", json={"pin": "1234"})
        assert logged_in.status_code == 200
        cookie = logged_in.headers["set-cookie"]
        assert "HttpOnly" in cookie
        assert "SameSite=strict" in cookie
        assert "1234" not in cookie
        assert client.get("/api/auth/status").json() == {"required": True, "authenticated": True}
        assert client.get("/api/generations").status_code == 200
        assert client.post("/api/library-roots", json={"display_name": "allowed", "path": str(tmp_path)}).status_code == 201

        assert client.post("/api/auth/logout").json() == {"required": True, "authenticated": False}
        assert client.get("/api/generations").status_code == 401


def test_lan_session_expiration_and_per_address_throttle(tmp_path):
    database_url = f"sqlite:///{(tmp_path / 'catalog.sqlite3').as_posix()}"
    now = [100.0]
    app = create_app(database_url, lan_security=lan_settings(), lan_clock=lambda: now[0])
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"pin": "0000"}).status_code == 401
        assert client.post("/api/auth/login", json={"pin": "0000"}).status_code == 429
        assert client.post("/api/auth/login", json={"pin": "1234"}).status_code == 429
        now[0] += 61
        assert client.post("/api/auth/login", json={"pin": "1234"}).status_code == 200
        assert client.get("/api/generations").status_code == 200
        now[0] += 61
        assert client.get("/api/generations").status_code == 401


def test_pin_verifier_is_salted_and_does_not_contain_the_pin():
    encoded = hash_pin("1234", iterations=100_000)
    assert is_valid_pin_hash(encoded)
    assert verify_pin("1234", encoded)
    assert not verify_pin("9999", encoded)
    assert "1234" not in encoded
