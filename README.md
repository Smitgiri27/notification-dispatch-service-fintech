# Inventory Reservation & Background Job Processing System

A production-ready backend API built with **FastAPI**, **SQLAlchemy 2.0**, **Alembic**, **JWT authentication**, **Redis** (with automatic database fallback), **asynchronous background job processing with exponential backoff & Dead Letter Queue**, **independent per-channel rate limiting**, **concurrency-safe stock reservations**, and mandatory **seven-year data retention**.

> **Existing Engine Preserved:** The original standalone SQLite reservation engine in `reservation_system/` and all 29 of its original unit, concurrency, and retention tests are preserved intact. See [DESIGN.md](DESIGN.md) for the standalone SQLite locking deep dive.

---

## Key Features

- **FastAPI REST API** with Pydantic v2 validation, consistent JSON success/error envelopes, and full Swagger/ReDoc/OpenAPI documentation.
- **JWT Authentication & RBAC** using `bcrypt` password hashing, access & refresh tokens, and admin-only protected operations (`restore`, `dead-letters`, `audit-logs`, `include_deleted=true`).
- **Concurrency-Safe Reservations** with atomic guarded conditional `UPDATE` statements (`available_stock >= quantity`), retry on SQLite lock contention, and PostgreSQL `SELECT ... FOR UPDATE` readiness.
- **Seven-Year Data Retention & Soft Deletes** enforced across **both** the API layer (`deleted_at`, `retention_until = +7 years`, restore endpoints, audit trail, validator preventing `< 7` years) and **database triggers** blocking physical `DELETE` on business tables and `UPDATE`/`DELETE` on `audit_logs`.
- **Pagination, Filtering, Search & Sorting** on all list endpoints (`page`, `limit`, `offset`, `status`, `search`, `sort_by`, `sort_order`) with enforced maximum page size limits.
- **Persistent Background Job Queue** surviving restarts with states `pending`, `processing`, `completed`, `failed`, and `dead_letter`, plus a real worker thread/CLI process.
- **Exponential Backoff Retries** using `delay = min(base_delay * (2 ** retry_count), maximum_delay)` (default schedule: `2s -> 4s -> 8s -> 16s -> 32s -> 60s`).
- **Dead Letter Queue (DLQ)** preserving original job payload, failure reason, full retry history, timestamps, admin inspection endpoints, and manual retry.
- **Independent Per-Channel Rate Limiting** for `rest_api`, `email`, `sms`, and `webhook` using Redis counters where available (with automatic DB-backed `rate_limit_records` fallback), HTTP `429`, `Retry-After`, and `X-RateLimit-*` headers.
- **Monitoring & Observability** via `/health`, `/ready`, `/metrics`, `X-Request-ID`, and `X-Process-Time-Ms`.
- **Docker & Docker Compose** stack with PostgreSQL 16, Redis 7, FastAPI API service, and dedicated background worker service.

---

## Technology Stack

- **Python 3.11+** (verified on Python 3.12.10 on Windows)
- **FastAPI** + **Uvicorn**
- **SQLAlchemy 2.0 ORM** + **Alembic** migrations
- **SQLite** (default local database, WAL mode) — migration-ready for **PostgreSQL 16**
- **Pydantic v2** + **pydantic-settings**
- **PyJWT** + **bcrypt**
- **Redis 7** (optional locally; automatic DB fallback)
- **HTTPX** (live webhook delivery & testing)
- **Pytest** + **pytest-cov**
- **OpenAPI 3.x / Swagger UI / ReDoc / Postman**
- **Docker & Docker Compose**

---

## Architecture & Database Schema

```text
Client / Swagger / Postman
        │
        ▼
  FastAPI (app/main.py)
   ├── RequestContextMiddleware (X-Request-ID, latency)
   ├── RestApiRateLimitMiddleware (rest_api channel)
   ├── Global Exception Handlers (consistent JSON errors)
   └── Routers: /auth, /products, /reservations, /jobs, /dead-letters, /audit-logs, /health, /ready, /metrics
        │
        ├── Services Layer (auth, product, reservation, job, audit, monitoring)
        ├── Redis (optional distributed queue & per-channel rate-limit counters)
        └── SQLAlchemy 2.0 + Alembic (SQLite default / PostgreSQL ready)
                 ▲
                 │
  BackgroundJobWorker (embedded in API or standalone CLI via `python -m app.workers.job_worker`)
   ├── Processes persisted jobs (retries + exponential backoff + DLQ)
   └── Periodic reservation expiry sweep
```

### Normalized Database Tables (Alembic `0001_initial_schema`)

| Table | Purpose | Key Constraints & Indexes |
| --- | --- | --- |
| `users` | Accounts, roles (`user`/`admin`), soft delete | Unique `email`, `username`; role check; indexes on `email`, `username`, `role`, `is_deleted`, `deleted_at`, `created_at` |
| `products` | Inventory items & stock levels | Unique `sku`; checks `total_stock >= 0`, `0 <= available_stock <= total_stock`, `price >= 0`; indexes on `sku`, `name`, `(status, is_deleted)` |
| `reservations` | Stock holds linked to products & users | FKs `product_id`, `user_id` (`RESTRICT`); checks `quantity > 0`, valid `status`; indexes on `(status, expires_at)`, `(product_id, is_deleted)`, `(user_id, status)` |
| `jobs` | Persistent background jobs & retry history | FK `created_by`; unique `idempotency_key`; valid `status`/`channel` checks; indexes on `(status, next_retry_at)`, `(channel, status)`, `job_type` |
| `dead_letter_jobs` | Exhausted failed jobs with full auditability | FK `original_job_id`, `retried_by`; indexes on `(status, channel)`, `original_job_id` |
| `audit_logs` | Immutable append-only compliance log | Triggers block `UPDATE` & `DELETE`; indexes on `(entity_type, entity_id)`, `action`, `actor_id`, `created_at` |
| `rate_limit_records` | DB fallback counters for per-channel quotas | Unique `(channel, subject_key, window_start)`; index on `(channel, expires_at)` |

All business tables include `created_at`, `updated_at`, `is_deleted`, `deleted_at`, and `retention_until`, and have `BEFORE DELETE` triggers blocking permanent removal.

---

## API Endpoints

### Authentication
| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `POST` | `/auth/register` | Public | Register a new user (`user` or `admin`) |
| `POST` | `/auth/login` | Public | Login and receive access + refresh JWTs |
| `POST` | `/auth/refresh` | Public | Exchange refresh token for new token pair |
| `GET` | `/auth/me` | Bearer | Get current user profile |

### Products
| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `POST` | `/products` | Bearer | Create a product |
| `GET` | `/products` | Bearer | Paginated/filtered/sorted product list (`include_deleted=true` admin only) |
| `GET` | `/products/{id}` | Bearer | Fetch product by UUID or SKU |
| `PUT` | `/products/{id}` | Bearer | Update details or adjust stock (`stock_delta` / `total_stock`) |
| `DELETE` | `/products/{id}` | Bearer | Soft-delete product (7-year retention) |
| `POST` | `/products/{id}/restore` | Admin | Restore soft-deleted product |

### Reservations
| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `POST` | `/reservations` | Bearer | Transaction-safe stock reservation |
| `GET` | `/reservations` | Bearer | Paginated/filtered/sorted reservation list |
| `GET` | `/reservations/{id}` | Bearer | Fetch reservation by ID |
| `PUT` | `/reservations/{id}` | Bearer | Update quantity, expiry, notes, or confirm/cancel |
| `DELETE` | `/reservations/{id}` | Bearer | Soft-delete reservation (releases stock if active) |
| `POST` | `/reservations/{id}/restore` | Admin | Restore soft-deleted reservation (`reactivate` optional) |

### Background Jobs & Dead Letter Queue
| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `POST` | `/jobs` | Bearer | Enqueue job (enforces target channel rate limit) |
| `GET` | `/jobs` | Bearer | Paginated/filtered/sorted job list |
| `GET` | `/jobs/{id}` | Bearer | Full job details including `retry_history` |
| `GET` | `/jobs/{id}/status` | Bearer | Lightweight job status view |
| `GET` | `/dead-letters` | Admin | Paginated list of dead-letter jobs |
| `GET` | `/dead-letters/{id}` | Admin | Inspect dead-letter entry |
| `POST` | `/dead-letters/{id}/retry` | Admin | Manually re-enqueue dead-letter job |

### Audit & System Monitoring
| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/audit-logs` | Admin | Paginated read-only append-only audit logs |
| `GET` | `/health` | Public | Liveness probe |
| `GET` | `/ready` | Public | Readiness probe (DB, Redis fallback, worker state) |
| `GET` | `/metrics` | Public | Job counts, channel breakdown, DLQ, inventory & retention metrics |

---

## API Documentation & Deliverables

- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **ReDoc:** `http://127.0.0.1:8000/redoc`
- **Exported OpenAPI JSON:** [docs/openapi.json](docs/openapi.json)
- **Postman Collection:** [docs/postman_collection.json](docs/postman_collection.json)
- **Screen Recording Guide (5–8 min):** [docs/SCREEN_RECORDING_GUIDE.md](docs/SCREEN_RECORDING_GUIDE.md)

---

## Local Setup on Windows (PowerShell)

### 1. Create and activate the virtual environment
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install dependencies
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3. Configure environment variables
```powershell
Copy-Item .env.example .env
```
Generate a strong JWT secret and paste it into `JWT_SECRET_KEY` inside `.env`:
```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```
> Never commit `.env`, passwords, or JWT signing keys to Git.

### 4. Run database migrations
```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

### 5. Start the FastAPI server
```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```
By default (`JOB_EMBEDDED_WORKER=true`), the background job worker starts automatically with the API.

### 6. (Optional) Run the standalone background worker
If running with `JOB_EMBEDDED_WORKER=false` (recommended in multi-process / Docker deployments):
```powershell
.\.venv\Scripts\python.exe -m app.workers.job_worker
```
Single-pass execution:
```powershell
.\.venv\Scripts\python.exe -m app.workers.job_worker --once
```

### 7. Run automated tests
```powershell
.\.venv\Scripts\python.exe -m pytest -v --tb=short
```

---

## Running with Docker & Docker Compose

1. Create `.env` with secure values (at minimum `JWT_SECRET_KEY` and `POSTGRES_PASSWORD`):
   ```powershell
   Copy-Item .env.example .env
   ```
2. Build and start PostgreSQL, Redis, API, and Worker:
   ```powershell
   docker compose up --build -d
   ```
3. Check service status & logs:
   ```powershell
   docker compose ps
   docker compose logs -f api worker
   ```
4. Stop services (volumes are preserved so data is never deleted):
   ```powershell
   docker compose down
   ```

---

## Seven-Year Data Retention Policy

1. **No physical deletes:** `DELETE /products/{id}` and `DELETE /reservations/{id}` only set `is_deleted = true`, `deleted_at = <now UTC>`, and `retention_until = <now + 7 years UTC>`.
2. **Leap-day safety:** Adding 7 years to `2028-02-29` yields `2035-02-28`.
3. **Config guard:** Setting `RETENTION_YEARS < 7` raises a Pydantic validation error at startup.
4. **Database triggers:** Both SQLite and PostgreSQL Alembic migrations install `BEFORE DELETE` triggers blocking hard deletes on `users`, `products`, `reservations`, `jobs`, and `dead_letter_jobs`, and blocking `UPDATE`/`DELETE` on `audit_logs`.
5. **Production note:** Application and database triggers protect records inside the DB, but true regulatory compliance also requires encrypted off-site backups, immutable/WORM storage policies, strict access control, and regular restore drills.

---

## Supported Background Job Types

| `job_type` | Default Channel | Description |
| --- | --- | --- |
| `email_notification` | `email` | Validates & dispatches email notification audit record |
| `sms_notification` | `sms` | Validates & dispatches SMS notification audit record |
| `webhook_dispatch` | `webhook` | Validates webhook URL; performs real HTTP POST when `live_http: true` |
| `rest_api_sync` | `rest_api` | Synchronizes active inventory & reservation snapshot |
| `reservation_confirmation` | `email` | Sends confirmation for a persisted reservation ID |
| `inventory_expiry_sweep` | `rest_api` | Expires overdue active reservations atomically |
| `inventory_audit_summary` | `rest_api` | Aggregates total products, reservations, and audit records |
| `failing_demo_task` | `webhook` | Deterministically fails (or recovers after `fail_attempts`) to test exponential backoff & DLQ |

---

## Publishing to GitHub

```powershell
git status
git add .
git commit -m "Add production FastAPI backend with jobs, DLQ, rate limiting, Alembic, and Docker"
git push origin main
```
