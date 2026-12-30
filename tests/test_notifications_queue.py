"""Comprehensive tests for queue-backed micro-lending notifications."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.models.job import Job
from app.providers.base import PermanentProviderError, TransientProviderError
from app.services.job_service import process_next_job
from app.utils.time_utils import utc_now
from tests.conftest import register_and_login


def _create_customer(client: TestClient, headers: dict[str, str], email: str = "rahul@store.example") -> int:
    res = client.post(
        "/customers",
        headers=headers,
        json={
            "full_name": "Rahul",
            "shop_name": "Rahul General Store",
            "email": email,
            "mobile_number": "+919876543210",
            "whatsapp_number": "+919876543210",
            "preferred_channel": "email",
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["data"]["id"])


def _get_template_id(client: TestClient, headers: dict[str, str], *, name: str, channel: str) -> int:
    res = client.get(f"/templates?channel={channel}&search={name}&limit=20", headers=headers)
    assert res.status_code == 200
    for item in res.json()["data"]:
        if item["name"] == name and item["channel"] == channel:
            return int(item["id"])
    raise AssertionError(f"Template {name} ({channel}) not found")


def _drain_worker(session_factory) -> None:
    while True:
        db = session_factory()
        try:
            job = process_next_job(db)
        finally:
            db.close()
        if job is None:
            break


def test_email_sms_whatsapp_notification_queue_and_mock_delivery(
    api_env: dict[str, object],
    user_auth: dict[str, object],
) -> None:
    client: TestClient = api_env["client"]  # type: ignore[assignment]
    session_factory = api_env["session_factory"]
    headers = user_auth["headers"]  # type: ignore[assignment]

    customer_id = _create_customer(client, headers)
    variables = {
        "customer_name": "Rahul",
        "shop_name": "Rahul General Store",
        "loan_id": "LN-1001",
        "loan_amount": "25000",
        "due_date": "2027-01-15",
    }

    queued_ids: dict[str, int] = {}
    for channel in ("email", "sms", "whatsapp"):
        tpl_id = _get_template_id(client, headers, name="loan_approved", channel=channel)
        res = client.post(
            "/notifications",
            headers=headers,
            json={
                "customer_id": customer_id,
                "template_id": tpl_id,
                "channel": channel,
                "variables": variables,
            },
        )
        assert res.status_code == 202, res.text
        data = res.json()["data"]
        assert data["status"] == "queued"
        assert data["is_simulated"] is True
        assert data["provider_mode"] == "mock"
        queued_ids[channel] = data["notification_id"]

    # Process all three queued jobs via background worker logic
    _drain_worker(session_factory)

    # Verify each channel transitioned to sent with clearly labeled mock provider metadata
    for channel, nid in queued_ids.items():
        status_res = client.get(f"/notifications/{nid}/status", headers=headers)
        assert status_res.status_code == 200
        st = status_res.json()
        assert st["status"] == "sent"
        assert st["is_simulated"] is True
        assert st["provider_name"] == f"mock_{channel}"
        assert st["provider_message_id"] is not None
        assert st["sent_at"] is not None

    # Filtering by channel and customer works
    filtered = client.get(
        f"/notifications?channel=whatsapp&customer_id={customer_id}&status=sent",
        headers=headers,
    )
    assert filtered.status_code == 200
    assert filtered.json()["pagination"]["total"] == 1


def test_missing_template_variables_and_channel_mismatch_rejected(
    client: TestClient,
    user_auth: dict[str, object],
) -> None:
    headers = user_auth["headers"]  # type: ignore[assignment]
    customer_id = _create_customer(client, headers)
    email_tpl_id = _get_template_id(client, headers, name="loan_approved", channel="email")

    # Missing required variables -> 422
    missing = client.post(
        "/notifications",
        headers=headers,
        json={
            "customer_id": customer_id,
            "template_id": email_tpl_id,
            "channel": "email",
            "variables": {"customer_name": "Rahul"},
        },
    )
    assert missing.status_code == 422
    assert "Missing required template variable" in missing.json()["error"]["message"]

    # Template channel mismatch -> 422
    mismatch = client.post(
        "/notifications",
        headers=headers,
        json={
            "customer_id": customer_id,
            "template_id": email_tpl_id,
            "channel": "sms",
            "variables": {
                "customer_name": "Rahul",
                "shop_name": "Rahul General Store",
                "loan_id": "LN-1",
                "loan_amount": "10000",
                "due_date": "2027-01-15",
            },
        },
    )
    assert mismatch.status_code == 422


def test_idempotency_prevents_duplicate_notifications(
    client: TestClient,
    user_auth: dict[str, object],
) -> None:
    headers = user_auth["headers"]  # type: ignore[assignment]
    customer_id = _create_customer(client, headers)
    tpl_id = _get_template_id(client, headers, name="payment_successful", channel="sms")

    payload = {
        "customer_id": customer_id,
        "template_id": tpl_id,
        "channel": "sms",
        "idempotency_key": "pay-success-LN100-01",
        "variables": {
            "customer_name": "Rahul",
            "shop_name": "Rahul General Store",
            "loan_id": "LN-100",
            "payment_amount": "2500",
        },
    }
    first = client.post("/notifications", headers=headers, json=payload)
    assert first.status_code == 202
    second = client.post("/notifications", headers=headers, json=payload)
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "DUPLICATE_NOTIFICATION"


def test_exponential_retry_max_retries_dlq_and_manual_retry(
    api_env: dict[str, object],
    user_auth: dict[str, object],
    admin_auth: dict[str, object],
) -> None:
    client: TestClient = api_env["client"]  # type: ignore[assignment]
    session_factory = api_env["session_factory"]
    headers = user_auth["headers"]  # type: ignore[assignment]
    admin_headers = admin_auth["headers"]  # type: ignore[assignment]

    customer_id = _create_customer(client, headers)
    tpl_id = _get_template_id(client, headers, name="overdue_payment_reminder", channel="email")

    res = client.post(
        "/notifications",
        headers=headers,
        json={
            "customer_id": customer_id,
            "template_id": tpl_id,
            "channel": "email",
            "max_retries": 2,
            "variables": {
                "customer_name": "Rahul",
                "shop_name": "Rahul General Store",
                "loan_id": "LN-99",
                "payment_amount": "5000",
                "due_date": "2026-12-01",
            },
        },
    )
    assert res.status_code == 202
    notif_id = res.json()["data"]["notification_id"]
    job_id = res.json()["data"]["job_id"]

    # Always raise transient error until DLQ
    class AlwaysFailProvider:
        provider_name = "mock_email"
        is_simulated = True

        def send(self, **_kwargs):
            raise TransientProviderError("Temporary SMTP outage")

    with patch("app.workers.handlers.get_provider", return_value=AlwaysFailProvider()):
        for expected_retry in (1, 2):
            db = session_factory()
            try:
                process_next_job(db)
            finally:
                db.close()

            st = client.get(f"/notifications/{notif_id}/status", headers=headers).json()
            assert st["status"] == "retrying"
            assert st["retry_count"] == expected_retry
            assert "Temporary SMTP outage" in st["error_message"]

            # Make job immediately eligible to verify backoff progression without sleeping
            db = session_factory()
            try:
                job = db.get(Job, job_id)
                assert job is not None
                job.next_retry_at = utc_now() - timedelta(seconds=1)
                db.commit()
            finally:
                db.close()

        # Final attempt exceeds max_retries=2 -> moves to DLQ
        db = session_factory()
        try:
            process_next_job(db)
        finally:
            db.close()

    st_dlq = client.get(f"/notifications/{notif_id}/status", headers=headers).json()
    assert st_dlq["status"] == "dead_letter"

    # Regular user forbidden from viewing DLQ
    assert client.get("/notifications/dead-letters", headers=headers).status_code == 403

    # Admin inspects DLQ and manually retries
    dlq_list = client.get("/notifications/dead-letters", headers=admin_headers)
    assert dlq_list.status_code == 200
    assert dlq_list.json()["pagination"]["total"] == 1
    dlq_id = dlq_list.json()["data"][0]["id"]

    retry_res = client.post(f"/notifications/dead-letters/{dlq_id}/retry", headers=admin_headers)
    assert retry_res.status_code == 200
    assert retry_res.json()["data"]["status"] == "retried"

    # Worker runs now with default healthy mock provider -> succeeds!
    _drain_worker(session_factory)
    st_final = client.get(f"/notifications/{notif_id}/status", headers=headers).json()
    assert st_final["status"] == "sent"
    assert st_final["is_simulated"] is True


def test_permanent_provider_error_skips_retries_to_dlq(
    api_env: dict[str, object],
    user_auth: dict[str, object],
    admin_auth: dict[str, object],
) -> None:
    client: TestClient = api_env["client"]  # type: ignore[assignment]
    session_factory = api_env["session_factory"]
    headers = user_auth["headers"]  # type: ignore[assignment]
    admin_headers = admin_auth["headers"]  # type: ignore[assignment]

    customer_id = _create_customer(client, headers)
    tpl_id = _get_template_id(client, headers, name="loan_rejected", channel="sms")

    res = client.post(
        "/notifications",
        headers=headers,
        json={
            "customer_id": customer_id,
            "template_id": tpl_id,
            "channel": "sms",
            "max_retries": 5,
            "variables": {
                "customer_name": "Rahul",
                "shop_name": "Rahul General Store",
                "loan_id": "LN-500",
            },
        },
    )
    assert res.status_code == 202
    notif_id = res.json()["data"]["notification_id"]

    class PermanentFailProvider:
        provider_name = "mock_sms"
        is_simulated = True

        def send(self, **_kwargs):
            raise PermanentProviderError("Invalid destination phone number")

    with patch("app.workers.handlers.get_provider", return_value=PermanentFailProvider()):
        db = session_factory()
        try:
            process_next_job(db)
        finally:
            db.close()

    st = client.get(f"/notifications/{notif_id}/status", headers=headers).json()
    assert st["status"] == "dead_letter"
    assert st["retry_count"] == 0  # skipped all retries!

    dlq_list = client.get("/notifications/dead-letters", headers=admin_headers)
    assert dlq_list.json()["pagination"]["total"] == 1


def test_independent_notification_channel_rate_limits_and_429(
    client: TestClient,
    user_auth: dict[str, object],
) -> None:
    headers = user_auth["headers"]  # type: ignore[assignment]
    customer_id = _create_customer(client, headers)
    sms_tpl = _get_template_id(client, headers, name="loan_rejected", channel="sms")
    wa_tpl = _get_template_id(client, headers, name="loan_approved", channel="whatsapp")
    email_tpl = _get_template_id(client, headers, name="loan_approved", channel="email")

    # SMS limit is 3 in conftest
    for i in range(3):
        r = client.post(
            "/notifications",
            headers=headers,
            json={
                "customer_id": customer_id,
                "template_id": sms_tpl,
                "channel": "sms",
                "variables": {"customer_name": "R", "shop_name": "S", "loan_id": f"L-{i}"},
            },
        )
        assert r.status_code == 202
        assert r.headers["X-RateLimit-Channel"] == "sms"

    blocked = client.post(
        "/notifications",
        headers=headers,
        json={
            "customer_id": customer_id,
            "template_id": sms_tpl,
            "channel": "sms",
            "variables": {"customer_name": "R", "shop_name": "S", "loan_id": "L-BLOCK"},
        },
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert blocked.headers["X-RateLimit-Remaining"] == "0"

    # WhatsApp (limit 4) and Email (limit 5) are unaffected
    wa_ok = client.post(
        "/notifications",
        headers=headers,
        json={
            "customer_id": customer_id,
            "template_id": wa_tpl,
            "channel": "whatsapp",
            "variables": {
                "customer_name": "R",
                "shop_name": "S",
                "loan_id": "L-WA",
                "loan_amount": "5000",
                "due_date": "2027-02-01",
            },
        },
    )
    assert wa_ok.status_code == 202
    assert wa_ok.headers["X-RateLimit-Channel"] == "whatsapp"

    email_ok = client.post(
        "/notifications",
        headers=headers,
        json={
            "customer_id": customer_id,
            "template_id": email_tpl,
            "channel": "email",
            "variables": {
                "customer_name": "R",
                "shop_name": "S",
                "loan_id": "L-EM",
                "loan_amount": "5000",
                "due_date": "2027-02-01",
            },
        },
    )
    assert email_ok.status_code == 202
    assert email_ok.headers["X-RateLimit-Channel"] == "email"


def test_concurrent_notification_queue_safety(
    api_env: dict[str, object],
) -> None:
    client: TestClient = api_env["client"]  # type: ignore[assignment]
    session_factory = api_env["session_factory"]
    auth = register_and_login(client, email="conc@example.com", username="concuser")
    headers = auth["headers"]  # type: ignore[assignment]
    customer_id = _create_customer(client, headers, email="shop@conc.example")
    tpl_id = _get_template_id(client, headers, name="loan_approved", channel="email")

    def _enqueue(idx: int) -> int:
        r = client.post(
            "/notifications",
            headers=headers,
            json={
                "customer_id": customer_id,
                "template_id": tpl_id,
                "channel": "email",
                "idempotency_key": f"conc-notif-{idx}",
                "variables": {
                    "customer_name": "Rahul",
                    "shop_name": "Rahul General Store",
                    "loan_id": f"LN-{idx}",
                    "loan_amount": "15000",
                    "due_date": "2027-03-01",
                },
            },
        )
        return r.status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        codes = list(pool.map(_enqueue, range(5)))

    assert codes == [202, 202, 202, 202, 202]
    _drain_worker(session_factory)

    listing = client.get("/notifications?status=sent&limit=20", headers=headers)
    assert listing.status_code == 200
    assert listing.json()["pagination"]["total"] == 5
