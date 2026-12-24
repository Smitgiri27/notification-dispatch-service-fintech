"""Tests for background jobs, exponential backoff, Dead Letter Queue, manual retry, and monitoring."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from app.models.job import Job
from app.services.job_service import claim_next_due_job, process_single_job
from app.utils.time_utils import utc_now
from app.workers.backoff import calculate_backoff_delay


def test_exponential_backoff_schedule_matches_specification() -> None:
    schedule = [calculate_backoff_delay(i, base_delay=2.0, maximum_delay=60.0) for i in range(6)]
    assert schedule == [2.0, 4.0, 8.0, 16.0, 32.0, 60.0]


def test_job_creation_success_and_status_endpoint(
    client: TestClient,
    api_env: dict[str, object],
    user_auth: dict[str, object],
) -> None:
    headers = user_auth["headers"]  # type: ignore[assignment]
    enq = client.post(
        "/jobs",
        headers=headers,
        json={
            "job_type": "email_notification",
            "channel": "email",
            "payload": {"to": "alice@example.com", "subject": "Hello", "body": "Reserved!"},
        },
    )
    assert enq.status_code == 202
    job_id = enq.json()["data"]["id"]
    assert enq.json()["data"]["status"] == "pending"

    factory = api_env["session_factory"]
    db = factory()  # type: ignore[misc]
    try:
        claimed = claim_next_due_job(db, preferred_job_id=job_id)
        assert claimed is not None
        assert claimed.status == "processing"
        done = process_single_job(db, job_id)
        assert done.status == "completed"
        assert done.completed_at is not None
        assert done.result["status"] == "dispatched"
    finally:
        db.close()

    status_res = client.get(f"/jobs/{job_id}/status", headers=headers)
    assert status_res.status_code == 200
    st = status_res.json()
    assert st["job_id"] == job_id
    assert st["status"] == "completed"
    assert st["retry_count"] == 0
    assert st["last_error"] is None


def test_failed_job_exponential_backoff_dlq_and_manual_retry(
    client: TestClient,
    api_env: dict[str, object],
    user_auth: dict[str, object],
    admin_auth: dict[str, object],
) -> None:
    user_headers = user_auth["headers"]  # type: ignore[assignment]
    admin_headers = admin_auth["headers"]  # type: ignore[assignment]

    enq = client.post(
        "/jobs",
        headers=user_headers,
        json={
            "job_type": "failing_demo_task",
            "channel": "webhook",
            "max_retries": 3,
            "payload": {"error_message": "Simulated downstream 503"},
        },
    )
    assert enq.status_code == 202
    job_id = enq.json()["data"]["id"]

    factory = api_env["session_factory"]
    recorded_delays: list[float | None] = []

    # Run attempts 1, 2, 3 (should schedule retries with delays 2s, 4s, 8s) and attempt 4 (move to DLQ)
    for attempt in range(4):
        db = factory()  # type: ignore[misc]
        try:
            job_row = db.get(Job, job_id)
            assert job_row is not None
            if attempt > 0:
                # Fast-forward next_retry_at so test runs instantly without sleeping.
                job_row.next_retry_at = utc_now() - timedelta(seconds=1)
                db.commit()
            claimed = claim_next_due_job(db, preferred_job_id=job_id)
            assert claimed is not None
            processed = process_single_job(db, job_id)
            recorded_delays.append(processed.retry_history[-1]["delay_seconds"])
            if attempt < 3:
                assert processed.status == "failed"
                assert processed.retry_count == attempt + 1
            else:
                assert processed.status == "dead_letter"
                assert processed.retry_count == 3
        finally:
            db.close()

    assert recorded_delays == [2.0, 4.0, 8.0, None]

    # Regular user cannot access Dead Letter Queue
    assert client.get("/dead-letters", headers=user_headers).status_code == 403

    # Admin inspects Dead Letter Queue
    dlq_list = client.get("/dead-letters", headers=admin_headers)
    assert dlq_list.status_code == 200
    assert dlq_list.json()["pagination"]["total"] == 1
    dlq_item = dlq_list.json()["data"][0]
    dlq_id = dlq_item["id"]
    assert dlq_item["original_job_id"] == job_id
    assert dlq_item["failure_reason"] == "Simulated downstream 503"
    assert len(dlq_item["retry_history"]) == 4

    # Admin triggers manual retry
    retry_res = client.post(f"/dead-letters/{dlq_id}/retry", headers=admin_headers)
    assert retry_res.status_code == 200
    retry_data = retry_res.json()["data"]
    assert retry_data["status"] == "retried"
    assert retry_data["new_job_id"] != job_id

    # Double retry rejected cleanly
    assert client.post(f"/dead-letters/{dlq_id}/retry", headers=admin_headers).status_code == 409

    # Verify monitoring endpoints report job & DLQ counts
    assert client.get("/health").status_code == 200
    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["database"]["status"] == "ok"

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    m = metrics.json()
    assert m["jobs"]["dead_letter"] == 1
    assert m["jobs"]["pending"] == 1
    assert m["dead_letter_jobs"] == 1
    assert m["jobs_by_channel"]["webhook"] == 2
    assert m["retention_policy_years"] == 7
