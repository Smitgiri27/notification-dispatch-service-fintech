"""Tests for independent per-channel rate limiting (DB fallback & mocked Redis backend)."""

from __future__ import annotations

from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.services.redis_client import redis_manager


def test_independent_per_channel_rate_limits_and_429_headers(
    client: TestClient,
    user_auth: dict[str, object],
) -> None:
    headers = user_auth["headers"]  # type: ignore[assignment]

    # SMS limit is configured to 3 per window in conftest.
    for i in range(3):
        res = client.post(
            "/jobs",
            headers=headers,
            json={
                "job_type": "sms_notification",
                "channel": "sms",
                "payload": {"to": "+15551234567", "message": f"Code {i}"},
            },
        )
        assert res.status_code == 202
        assert res.headers["X-RateLimit-Channel"] == "sms"
        assert res.headers["X-RateLimit-Limit"] == "3"

    # 4th SMS request hits HTTP 429 with Retry-After and consistent error envelope.
    blocked_sms = client.post(
        "/jobs",
        headers=headers,
        json={
            "job_type": "sms_notification",
            "channel": "sms",
            "payload": {"to": "+15551234567", "message": "Blocked"},
        },
    )
    assert blocked_sms.status_code == 429
    assert int(blocked_sms.headers["Retry-After"]) >= 1
    assert blocked_sms.headers["X-RateLimit-Remaining"] == "0"
    assert blocked_sms.json()["success"] is False
    assert blocked_sms.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"

    # Email channel (limit 5) MUST remain completely unaffected by exhausted SMS quota!
    email_res = client.post(
        "/jobs",
        headers=headers,
        json={
            "job_type": "email_notification",
            "channel": "email",
            "payload": {"to": "alice@example.com", "subject": "Independent quota"},
        },
    )
    assert email_res.status_code == 202
    assert email_res.headers["X-RateLimit-Channel"] == "email"
    assert email_res.headers["X-RateLimit-Limit"] == "5"
    assert email_res.headers["X-RateLimit-Remaining"] == "4"

    # Webhook channel (limit 4) is also completely independent!
    webhook_res = client.post(
        "/jobs",
        headers=headers,
        json={
            "job_type": "webhook_dispatch",
            "channel": "webhook",
            "payload": {"url": "https://example.com/hook", "body": {"event": "ok"}},
        },
    )
    assert webhook_res.status_code == 202
    assert webhook_res.headers["X-RateLimit-Channel"] == "webhook"
    assert webhook_res.headers["X-RateLimit-Limit"] == "4"
    assert webhook_res.headers["X-RateLimit-Remaining"] == "3"


def test_redis_backed_rate_limiter_when_redis_available(
    client: TestClient,
    user_auth: dict[str, object],
    monkeypatch,
) -> None:
    monkeypatch.setenv("REDIS_ENABLED", "true")
    from app.config import get_settings

    get_settings.cache_clear()

    fake_pipe = MagicMock()
    fake_pipe.execute.return_value = [1, True]
    fake_redis = MagicMock()
    fake_redis.pipeline.return_value = fake_pipe
    fake_redis.ping.return_value = True
    redis_manager.set_client(fake_redis)

    headers = user_auth["headers"]  # type: ignore[assignment]
    res = client.post(
        "/jobs",
        headers=headers,
        json={
            "job_type": "email_notification",
            "channel": "email",
            "payload": {"to": "bob@example.com", "subject": "Redis counter test"},
        },
    )
    assert res.status_code == 202
    assert res.headers["X-RateLimit-Backend"] == "redis"
    fake_pipe.incr.assert_called_once()
