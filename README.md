# API & Data Layer – Queue-Backed Notification Service for a Micro-Lending Startup

A queue-backed backend service for a micro-lending startup serving small shop owners that sends **Email**, **SMS**, and **WhatsApp** notifications from reusable templates, with **exponential-backoff retries**, **independent per-channel rate limits**, and a **Dead Letter Queue (DLQ)**.

> Built by extending the existing **Inventory Reservation & Background Job Processing System** inside this repository. All existing authentication, database configuration, Alembic migrations, background workers, retry logic, rate limiting, DLQ, inventory endpoints, and tests are preserved.

---

## Project Objective

Provide a reliable, auditable API and data layer so a micro-lending platform can:

1. Manage small shop owner **customers** and their preferred communication channels.
2. Manage reusable **notification templates** with safe `{{variable}}` validation (preventing unsafe template injection).
3. Queue **Email, SMS, and WhatsApp** notifications asynchronously without blocking API requests.
4. Process deliveries via **background workers** with exponential backoff retries and idempotency protection.
5. Enforce **independent per-channel rate limits** with HTTP `429`, `Retry-After`, and `X-RateLimit-*` headers.
6. Capture permanent failures in a **Dead Letter Queue (DLQ)** with admin inspection and audited manual retries.

---

## System Architecture

```text
Client / Swagger / Postman
        │
        ▼
  FastAPI (app/main.py)
   ├── RequestContextMiddleware (X-Request-ID, latency)
   ├── RestApiRateLimitMiddleware (rest_api quota; POST /notifications & /jobs enforce target channel quota)
   ├── Global Exception Handlers (consistent JSON error envelope)
   └── Routers:
        ├── /auth            (JWT register, login, refresh, me)
        ├── /customers       (CRUD, pagination, soft delete)
        ├── /templates       (CRUD, safe {{var}} validation, 18 default templates)
        ├── /notifications   (queue, list, detail, status, /dead-letters, manual retry)
        ├── /jobs            (existing background job queue API)
        ├── /dead-letters    (existing job DLQ API)
        ├── /products        (preserved inventory API)
        ├── /reservations    (preserved reservation API)
        ├── /audit-logs      (admin-only append-only compliance log)
        └── /health, /ready, /metrics
        │
        ▼
  Services Layer (customer, template, template_renderer, notification, job, audit, auth, monitoring)
        │
        ├── Redis (optional; automatic DB fallback via rate_limit_records & jobs tables)
        └── SQLAlchemy 2.0 + Alembic (SQLite default / PostgreSQL ready)
                 ▲
                 │
  BackgroundJobWorker (embedded in API or standalone CLI: python -m app.workers.job_worker)
   ├── Executes send_email_notification / send_sms_notification / send_whatsapp_notification
   ├── Uses clean provider adapters (app/providers/: mock by default, live via env vars)
   ├── Exponential backoff retries for TransientProviderError
   └── Immediate DLQ transfer for PermanentProviderError or exhausted max_retries
```

---

## Technologies Used

- **Python 3.12** / **FastAPI** / **Uvicorn**
- **SQLAlchemy 2.0** + **Alembic** migrations (SQLite WAL default, PostgreSQL-ready)
- **Pydantic v2** + **pydantic-settings**
- **PyJWT** + **bcrypt** (JWT authentication & RBAC)
- **Redis 7** (optional; automatic database fallback)
- **HTTPX** (HTTP SMS/WhatsApp provider adapters & webhook dispatch)
- **Pytest** (automated test suite)
- **OpenAPI 3.x / Swagger UI / ReDoc / Postman**

---

## Features

### Customer Management (`/customers`)
- Stores: `id`, `full_name`, `shop_name`, `email`, `mobile_number`, `whatsapp_number`, `preferred_channel` (`email` | `sms` | `whatsapp`), `account_status` (`active` | `inactive` | `suspended`), `created_at`, `updated_at`, plus soft-delete/retention columns.
- Validated with Pydantic; soft deletion on `DELETE /customers/{customer_id}` protected by SQLite `BEFORE DELETE` trigger.
- Paginated, searchable (`full_name`, `shop_name`, `email`), filterable by `account_status` and `preferred_channel`.

### Notification Template Management (`/templates`)
- Supports dynamic variables: `{{customer_name}}`, `{{shop_name}}`, `{{loan_amount}}`, `{{due_date}}`, `{{payment_amount}}`, `{{loan_id}}`.
- Safe regex-only variable renderer (`app/services/template_renderer.py`) rejects attribute access (`{{a.b}}`), expressions, and control blocks (`{% ... %}`).
- Requires `subject` for `email` templates.
- **18 example templates** are automatically seeded on startup (6 scenarios × 3 channels: `email`, `sms`, `whatsapp`):
  1. `loan_application_received`
  2. `loan_approved`
  3. `loan_rejected`
  4. `loan_repayment_reminder`
  5. `payment_successful`
  6. `overdue_payment_reminder`

### Queue-Backed Notification Service (`/notifications`)
- `POST /notifications` validates customer (active), template (active & matches channel), renders variables, saves the notification with status `queued`, enqueues a background job, and returns `202 Accepted` with `notification_id`, `job_id`, `provider_mode`, and `is_simulated`.
- Statuses supported: `queued`, `processing`, `sent`, `failed`, `retrying`, `dead_letter`.
- Supports `idempotency_key` to prevent duplicate notifications.

### Email, SMS & WhatsApp Providers (`app/providers/`)
- Clean abstract interface `NotificationProvider` with separate adapters:
  - `email_provider.py`: `MockEmailProvider` / `SmtpEmailProvider`
  - `sms_provider.py`: `MockSmsProvider` / `HttpSmsProvider`
  - `whatsapp_provider.py`: `MockWhatsAppProvider` / `HttpWhatsAppProvider`
- Configured exclusively via environment variables (`NOTIFICATION_PROVIDER_MODE`, `SMTP_*`, `SMS_PROVIDER_*`, `WHATSAPP_PROVIDER_*`). **Never hardcodes credentials.**
- **Honest simulation:** When `NOTIFICATION_PROVIDER_MODE=mock` (default) or credentials are absent, mock adapters return `is_simulated: true` and `provider_name: mock_email | mock_sms | mock_whatsapp`. Simulated deliveries are never reported as real external deliveries.

### Retry Mechanism & Exponential Backoff
- Formula: `delay = min(base_delay * (2 ** retry_count), max_delay)` (default: `2s -> 4s -> 8s -> 16s -> 32s -> 60s`).
- `TransientProviderError` retries automatically up to `max_retries`.
- `PermanentProviderError` skips remaining retries and moves directly to the DLQ.
- Duplicate sends on retry are prevented by an idempotency check (`if notification.status == "sent"`).

### Independent Per-Channel Rate Limiting
Configurable via `.env`:
- `email`: `20` requests / `60` seconds
- `sms`: `10` requests / `60` seconds
- `whatsapp`: `15` requests / `60` seconds
- `webhook`: `30` requests / `60` seconds
- `rest_api`: `60` requests / `60` seconds

Exceeding a channel limit returns HTTP `429` with `Retry-After` and `X-RateLimit-*` headers. Consuming one channel's quota never affects another.

### Dead Letter Queue (DLQ)
- Permanently failed notifications are recorded in `dead_letter_notifications` (and `dead_letter_jobs`) with `notification_id`, `channel`, `failure_reason`, and `retry_count`.
- Admin endpoints:
  - `GET /notifications/dead-letters`
  - `POST /notifications/dead-letters/{dlq_id}/retry` (writes audit trail)
  - Existing `GET /dead-letters` and `POST /dead-letters/{dead_letter_id}/retry` remain preserved.

---

## API Endpoints Summary

### Customers (Bearer Auth)
| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/customers` | Create customer |
| `GET` | `/customers` | List customers (paginated, filterable, searchable) |
| `GET` | `/customers/{customer_id}` | Get customer details |
| `PUT` | `/customers/{customer_id}` | Update customer |
| `DELETE` | `/customers/{customer_id}` | Soft-delete customer |

### Notification Templates (Bearer Auth)
| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/templates` | Create template |
| `GET` | `/templates` | List templates (filter by `channel`, `is_active`, `search`) |
| `GET` | `/templates/{template_id}` | Get template details |
| `PUT` | `/templates/{template_id}` | Update template |
| `DELETE` | `/templates/{template_id}` | Soft-delete template |

### Notifications (Bearer Auth / Admin for DLQ)
| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/notifications` | Queue Email/SMS/WhatsApp notification (`202 Accepted`) |
| `GET` | `/notifications` | List notifications (filter by `channel`, `customer_id`, `status`) |
| `GET` | `/notifications/{notification_id}` | Get full notification details |
| `GET` | `/notifications/{notification_id}/status` | Get delivery status & retry telemetry |
| `GET` | `/notifications/dead-letters` | List dead-letter notifications (Admin only) |
| `POST` | `/notifications/dead-letters/{dlq_id}/retry` | Manually retry dead-letter notification (Admin only) |

*(Existing endpoints for `/auth`, `/products`, `/reservations`, `/jobs`, `/dead-letters`, `/audit-logs`, `/health`, `/ready`, `/metrics` remain available and documented in Swagger UI.)*

---

## Setup & Installation

```powershell
# 1. Create and activate virtual environment (if not already present)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Copy environment template
Copy-Item .env.example .env
```

---

## Database Migrations

```powershell
# Apply all migrations (creates new tables and preserves existing data)
.\.venv\Scripts\alembic.exe upgrade head

# Check current revision
.\.venv\Scripts\alembic.exe current
```

---

## Running the API & Background Worker

```powershell
# Start FastAPI server (embedded worker starts automatically when JOB_EMBEDDED_WORKER=true)
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --reload

# Optional: run standalone background worker process
.\.venv\Scripts\python.exe -m app.workers.job_worker

# Run a single worker pass (useful for debugging/cron)
.\.venv\Scripts\python.exe -m app.workers.job_worker --once
```

---

## Running Automated Tests

All tests use isolated SQLite databases and mock providers (no real emails, SMS, or WhatsApp messages are sent).

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---

## API Documentation

- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **ReDoc:** `http://127.0.0.1:8000/redoc`
- **OpenAPI Spec:** [docs/openapi.json](docs/openapi.json) (`http://127.0.0.1:8000/openapi.json`)
- **Postman Collection:** [docs/postman_collection.json](docs/postman_collection.json)
