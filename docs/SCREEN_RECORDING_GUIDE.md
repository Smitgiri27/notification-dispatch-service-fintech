# Screen Recording Demonstration Guide (5–8 Minutes)

Use this step-by-step script to record a clear, polished demo of the **Inventory Reservation & Background Job Processing System**.

---

## Pre-Recording Setup (Before Pressing Record)
- Open a PowerShell terminal in `C:\reservation safe`.
- Ensure the virtual environment is activated: `.\.venv\Scripts\Activate.ps1`
- Ensure migrations are applied: `python -m alembic upgrade head`
- Keep your browser ready to open `http://127.0.0.1:8000/docs`.

---

## Demo Walkthrough

### 1. Start the Application (~0:30)
Run in PowerShell:
```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Point out:
- Schema & triggers are ready via Alembic.
- Embedded `BackgroundJobWorker` starts automatically.
- Graceful fallback to DB-backed queue & rate limiter if Redis is not running locally.

### 2. Open Swagger Documentation (~0:30)
- Visit `http://127.0.0.1:8000/docs` (and briefly show `/redoc` and `/health`).
- Highlight endpoint groups: Authentication, Products, Reservations, Background Jobs, Dead Letter Queue, Audit Logs, and System Monitoring.

### 3. Register and Log In (~0:45)
- Call `POST /auth/register` with `role: "admin"`:
  ```json
  { "email": "admin@example.com", "username": "admin", "password": "StrongPass123!", "role": "admin" }
  ```
- Call `POST /auth/login` with those credentials.
- Copy `data.access_token`, click **Authorize** at the top of Swagger UI, paste it, and verify `GET /auth/me`.

### 4. Create a Product (~0:30)
- Call `POST /products`:
  ```json
  { "sku": "DEMO-KB-001", "name": "Mechanical Keyboard", "price": 99.99, "total_stock": 10 }
  ```
- Copy the returned `id`. Note `available_stock == total_stock == 10`.

### 5. Create a Reservation (~0:30)
- Call `POST /reservations`:
  ```json
  { "product_id": "<PRODUCT_ID>", "quantity": 3, "expiry_seconds": 600, "notes": "Demo hold" }
  ```
- Call `GET /products/<PRODUCT_ID>` to show `available_stock` dropped atomically to `7`.

### 6. Demonstrate Pagination (~0:30)
- Call `GET /products?page=1&limit=5&sort_by=created_at&sort_order=desc`.
- Point out the `pagination` metadata (`page`, `limit`, `total`, `total_pages`).

### 7. Demonstrate Soft Deletion (~0:30)
- Call `DELETE /products/<PRODUCT_ID>`.
- Highlight `is_deleted: true`, `deleted_at`, and `retention_until` (exactly **7 years** in the future).
- Call `GET /products/<PRODUCT_ID>` (returns `404` with consistent error JSON).
- Call `GET /products?include_deleted=true` (admin can still see it).

### 8. Restore a Deleted Record (~0:30)
- Call `POST /products/<PRODUCT_ID>/restore`.
- Show `is_deleted: false` and `deleted_at: null`.
- Optionally call `GET /audit-logs?entity_id=<PRODUCT_ID>` to show immutable `PRODUCT_CREATED`, `PRODUCT_SOFT_DELETED`, and `PRODUCT_RESTORED` entries.

### 9. Create a Background Job (~0:30)
- Call `POST /jobs`:
  ```json
  {
    "job_type": "email_notification",
    "channel": "email",
    "payload": { "to": "alice@example.com", "subject": "Hold Confirmed", "body": "3 units held." }
  }
  ```
- Note the `202 Accepted` response and `X-RateLimit-*` headers.

### 10. Demonstrate Successful Job Processing (~0:30)
- Wait 1–2 seconds and call `GET /jobs/<JOB_ID>/status`.
- Show `status: "completed"`, `retry_count: 0`, `last_error: null`, and timestamps.

### 11. Demonstrate Failed Job Retries & Exponential Backoff (~1:00)
- Call `POST /jobs`:
  ```json
  {
    "job_type": "failing_demo_task",
    "channel": "webhook",
    "max_retries": 3,
    "payload": { "error_message": "Simulated downstream 503" }
  }
  ```
- Poll `GET /jobs/<FAIL_JOB_ID>` every few seconds to show:
  - `retry_count` incrementing `1 -> 2 -> 3`
  - `retry_history` recording `delay_seconds`: **2s -> 4s -> 8s** (`min(base * 2^retry_count, max_delay)`).

### 12. Demonstrate Dead-Letter Handling (~0:45)
- After the final failure, call `GET /dead-letters`.
- Highlight preserved `original_job_id`, `failure_reason`, `retry_history`, and timestamps.
- Call `POST /dead-letters/<DLQ_ID>/retry` to show safe manual retry creating a new job ID without deleting the DLQ history.

### 13. Show Independent Channel Rate Limiting (~0:45)
- Send requests to `POST /jobs` with `channel: "sms"` until you hit `429 Too Many Requests` (default SMS limit is 10/min).
- Point out the `Retry-After` header and consistent `RATE_LIMIT_EXCEEDED` JSON error body.
- Immediately send a `POST /jobs` request with `channel: "email"` to show it succeeds (`202`) because each channel has an independent quota!

### 14. Show Job Status & Monitoring Endpoints (~0:30)
- Open `GET /ready` and `GET /metrics`.
- Highlight counts for `jobs` (`total`, `pending`, `processing`, `completed`, `failed`, `dead_letter`), `jobs_by_channel`, `dead_letter_jobs`, `rate_limit_backend`, and `retention_policy_years: 7`.
