"""Shared Pytest fixtures for isolated FastAPI + SQLAlchemy API tests."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.config import get_settings
from app.database import configure_database, get_session_factory
from app.main import create_app
from app.models.base import Base
from app.services.redis_client import redis_manager


@pytest.fixture
def api_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[dict[str, object], None, None]:
    """Configure an isolated SQLite DB per test with Redis disabled by default."""
    db_file = tmp_path / "test_app.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("REDIS_ENABLED", "false")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-at-least-32-characters-long-123456")
    monkeypatch.setenv("JOB_EMBEDDED_WORKER", "false")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_API_LIMIT", "100")
    monkeypatch.setenv("RATE_LIMIT_API_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RATE_LIMIT_EMAIL_LIMIT", "5")
    monkeypatch.setenv("RATE_LIMIT_EMAIL_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RATE_LIMIT_SMS_LIMIT", "3")
    monkeypatch.setenv("RATE_LIMIT_SMS_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RATE_LIMIT_WEBHOOK_LIMIT", "4")
    monkeypatch.setenv("RATE_LIMIT_WEBHOOK_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RATE_LIMIT_WHATSAPP_LIMIT", "4")
    monkeypatch.setenv("RATE_LIMIT_WHATSAPP_WINDOW_SECONDS", "60")
    monkeypatch.setenv("NOTIFICATION_PROVIDER_MODE", "mock")
    monkeypatch.setenv("JOB_MAX_RETRIES", "3")
    monkeypatch.setenv("JOB_BACKOFF_BASE_DELAY_SECONDS", "2.0")
    monkeypatch.setenv("JOB_BACKOFF_MAX_DELAY_SECONDS", "60.0")
    monkeypatch.setenv("MAX_PAGE_SIZE", "20")

    get_settings.cache_clear()
    redis_manager.reset()
    engine = configure_database(db_url)
    Base.metadata.create_all(bind=engine)

    app = create_app()
    with TestClient(app) as client:
        yield {
            "client": client,
            "engine": engine,
            "db_path": db_file,
            "db_url": db_url,
            "session_factory": get_session_factory(),
        }

    redis_manager.reset()
    engine.dispose()
    get_settings.cache_clear()


@pytest.fixture
def client(api_env: dict[str, object]) -> TestClient:
    return api_env["client"]  # type: ignore[return-value]


def register_and_login(
    client: TestClient,
    *,
    email: str,
    username: str,
    password: str = "StrongPass123!",
    role: str = "user",
) -> dict[str, object]:
    reg = client.post(
        "/auth/register",
        json={
            "email": email,
            "username": username,
            "password": password,
            "full_name": f"{username} Test",
            "role": role,
        },
    )
    assert reg.status_code == 201, reg.text
    login = client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    tokens = login.json()["data"]
    return {
        "user": tokens["user"],
        "access_token": tokens["access_token"],
        "refresh_token": tokens["refresh_token"],
        "headers": {"Authorization": f"Bearer {tokens['access_token']}"},
    }


@pytest.fixture
def user_auth(client: TestClient) -> dict[str, object]:
    return register_and_login(
        client,
        email="user@example.com",
        username="regularuser",
        role="user",
    )


@pytest.fixture
def admin_auth(client: TestClient) -> dict[str, object]:
    return register_and_login(
        client,
        email="admin@example.com",
        username="adminuser",
        role="admin",
    )
