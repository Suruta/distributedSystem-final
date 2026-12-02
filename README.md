# Campus Resource Booking – Distributed Systems Project

A concurrency-safe booking backend for campus **rooms, labs and equipment**
(FastAPI · PostgreSQL · Redis · MinIO AIStor (S3) · nginx · Docker Compose).

Key properties: no double bookings under races, **idempotent** retries (`Idempotency-Key`), automatic failover across
3 API replicas, graceful degradation when Redis/S3 fail, RBAC (user/admin), migrations + seed, 82 automated tests (96 % coverage)
including **fault-injection** tests.

---

## 1. Prerequisites

| Tool | Version | Check |
|---|---|---|
| Docker Engine / Docker Desktop | with **Compose v2** (≥ 2.20) | `docker compose version` |
| A **MinIO AIStor license file** | the same `minio.license` you used in the storage lab | see step 2 |
| Free ports | `8080` (API), `9000` + `9001` (MinIO) | |

Python is **not** needed to run the project (only for the optional chaos tests, section 6).

## 2. Run it (5 steps)

```bash
# 1) Get the code
git clone <your-repo-url> campus-booking
cd campus-booking

# 2) Put the MinIO license in the project root (file name must be exactly minio.license).
#    The image quay.io/minio/aistor/minio refuses to start without it. It is git-ignored.
cp /path/to/your/minio.license ./minio.license

# 3) Build and start EVERYTHING (postgres, redis, minio, migrations+seed, 3 API replicas, nginx)
docker compose up --build -d

# 4) Wait ~30-60 s for the first start, then check that all services are healthy
#    (migrate shows "Exited (0)" - that is correct, it is a one-shot job)
docker compose ps
curl http://localhost:8080/health/ready
#   -> {"status":"ok","instance":"...","dependencies":{"database":true,"redis":true,"object_storage":true}}

# 5) Open the interactive API docs
#    http://localhost:8080/docs
```

> Step 3 is the **single command** that boots the whole stack. Order is handled automatically:
> Postgres → `migrate` (Alembic migrations + seed data, then exits) → 3 × `app` → `nginx`.

| What | URL |
|---|---|
| Swagger UI (try the API here) | http://localhost:8080/docs |
| ReDoc | http://localhost:8080/redoc |
| OpenAPI spec (also saved in `docs/openapi.json`) | http://localhost:8080/openapi.json |
| MinIO console | http://localhost:9001 (`minioadmin` / `minioadminpassword`) |

**Seeded demo accounts**

| Role | E-mail | Password |
|---|---|---|
| admin | `admin@campus.kz` | `Admin12345` |
| user | `student@campus.kz` | `Student12345` |

Stop: `docker compose down` · Stop and wipe all data: `docker compose down -v`

## 3. Try it in 2 minutes

### Option A – Swagger UI (easiest, works on every OS)
1. Open http://localhost:8080/docs → click **Authorize** → username `student@campus.kz`, password `Student12345` → *Authorize*.
2. `GET /api/v1/resources` → *Try it out* → *Execute*; copy a resource `id`.
3. `POST /api/v1/bookings` → set header `Idempotency-Key` to any 8+ char unique string (e.g. `my-first-booking-1`) and body
   ```json
   { "resource_id": "<id>", "start_time": "2030-01-15T10:00:00+06:00", "end_time": "2030-01-15T11:00:00+06:00", "purpose": "Study group" }
   ```
   (use a future date). → `201 Created`.
4. **Execute the same request again** with the same key → same booking, response header `idempotent-replayed: true` (no duplicate).
5. Change the key but keep the time → `409 slot_taken` (double-booking prevented).

### Option B – curl (Linux / macOS / Git-Bash)
```bash
B=http://localhost:8080/api/v1
TOKEN=$(curl -s -X POST $B/auth/login -d 'username=student@campus.kz&password=Student12345' \
        | sed -E 's/.*"access_token":"([^"]+)".*/\1/')
AUTH="Authorization: Bearer $TOKEN"

# list resources (filters: type, min_capacity, building_id, q, available_from/available_to)
curl -s "$B/resources?type=room&min_capacity=10" -H "$AUTH"

RID=<paste a resource id>
curl -i -X POST $B/bookings -H "$AUTH" -H "Idempotency-Key: demo-key-0001" -H 'Content-Type: application/json' \
  -d "{\"resource_id\":\"$RID\",\"start_time\":\"2030-01-15T10:00:00+00:00\",\"end_time\":\"2030-01-15T11:00:00+00:00\"}"
# repeat the exact command -> same booking, "idempotent-replayed: true"
```

### See the load balancer working
```bash
for i in 1 2 3 4 5 6; do curl -s -D- -o /dev/null http://localhost:8080/health | grep -i x-served-by; done
# x-served-by shows 3 different container ids (round-robin across replicas)
```

## 4. API overview (21 endpoints, prefix `/api/v1`)

| # | Module | Endpoint | Who | Notes |
|---|---|---|---|---|
| 1 | Auth | `POST /auth/register` | public | validates e-mail, password strength; always role `user` |
| 2 | Auth | `POST /auth/login` | public | OAuth2 form (`username` = e-mail) → JWT |
| 3 | Auth | `GET /auth/me` | user | profile |
| 4 | Resources | `POST /resources` | admin | create room/lab/equipment |
| 5 | Resources | `GET /resources` | user | **filtered + paginated** (building, type, min capacity, name, free in time window); Redis cached |
| 6 | Resources | `GET /resources/{id}` / `PATCH` / `DELETE` | user / admin | details, update, soft-deactivate |
| 7 | Resources | `GET /resources/{id}/availability?day=YYYY-MM-DD` | user | busy slots (no personal data) |
| 8 | Storage | `POST /resources/{id}/files` · `GET …/files` | admin · user | upload photo/PDF to **MinIO**; downloads via short-lived presigned URLs |
| 9 | Buildings | `POST /buildings` · `GET /buildings` | admin · user | |
| 10 | Bookings | `POST /bookings` | user | **requires `Idempotency-Key`**; business rules: future start, 15 min–4 h, max 3 active/user, no overlap, auto-confirm or `pending` if approval required |
| 11 | Bookings | `GET /bookings`, `GET /bookings/{id}` | user (own) / admin (all) | filters: status, resource, time range, user (admin) |
| 12 | Bookings | `POST /bookings/{id}/cancel` | owner (≥ 60 min before start) / admin | state transition, repeat = no-op |
| 13 | Bookings | `POST /bookings/{id}/approve` · `/reject` | admin | pending → confirmed / rejected |
| 14 | Ops | `GET /health`, `GET /health/ready` | public | liveness / readiness (`degraded` if Redis or S3 down) |

Full contract: Swagger UI or [`docs/openapi.json`](docs/openapi.json).

## 5. Running the tests

### Easiest: inside Docker (no Python needed)
```bash
docker compose --profile test run --rm --build tests
```
Runs **unit + integration + concurrency/fault-injection tests (82 tests)** against a throw-away `bookings_test` database in the
running Postgres container and prints the **coverage report** (fails if < 85 %; measured: **96 %**).
(Postgres must be up: `docker compose up -d postgres` is enough.)

### Without Docker for the app (local Python 3.12 + any PostgreSQL ≥ 13 on localhost:5432)
```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
# a superuser role "bookings"/"bookings" must exist, or set TEST_DATABASE_URL=postgresql+psycopg://user:pass@host:5432/bookings_test
pytest --cov=app --cov-report=term-missing
```
The test database is created automatically and its schema is built by the real Alembic migration.

| Layer | Folder | What it proves |
|---|---|---|
| Unit | `tests/unit` | pure business rules (state machine, time windows, cancellation policy), JWT/bcrypt, validation, cache degradation |
| Integration | `tests/integration` | every endpoint through FastAPI + real PostgreSQL: RBAC, filters, pagination, idempotency, quotas, uploads |
| Concurrency | `tests/concurrency/test_race_conditions.py` | 12 users race for one slot → exactly 1 wins; 10 parallel retries with one key → 1 booking; quota race; approve-vs-cancel race; DB constraint bypass attempt |
| Fault injection | `tests/concurrency/test_fault_injection.py` | crash before commit, lost response after commit, DB outage, DB connection killed mid-transaction, Redis outage, S3 outage, orphan-blob compensation |
| Chaos (E2E) | `tests/e2e` | **real stack**: SIGKILL an API replica under load, stop/start PostgreSQL, stop Redis |

## 6. Fault-injection on the real stack (node restarts)

Automated (needs the stack running + Python on the host):
```bash
docker compose up --build -d
python -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
E2E=1 pytest tests/e2e -v          # Windows PowerShell:  $env:E2E=1; pytest tests/e2e -v
```
It (1) fires 18 booking requests from 6 users while **killing one API container** and restarting it – every request must end
`201`, with exactly 18 bookings and no duplicates; (2) **stops PostgreSQL** – API must answer `503` fast, then recover and
replay the same idempotency key exactly once; (3) **stops Redis** – API must keep serving (degraded).

Manual experiments:
```bash
docker kill $(docker compose ps -q app | head -n1)      # kill one replica
curl -i http://localhost:8080/health                    # still 200 (other replica answers)
docker compose up -d                                    # compose restarts the dead replica
docker compose up -d --scale app=5                      # scale out to 5 replicas
docker compose stop redis && curl -s http://localhost:8080/health/ready   # "degraded"
docker compose stop postgres && curl -i http://localhost:8080/health/ready # 503 (CP: refuses rather than guesses)
docker compose start redis postgres
```

## 7. Architecture & design documents

| Document | Content |
|---|---|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | **HLD diagram**, **CAP/PACELC justification**, concurrency & idempotency design, failure matrix, **LLD** (class diagram, sequence diagram, state machine), security |
| [`docs/ERD.md`](docs/ERD.md) | **ERD**, 3NF argument, constraints & indexes |
| [`docs/openapi.json`](docs/openapi.json) | OpenAPI 3 spec (also live at `/docs`) |
| [`docs/GIT_WORKFLOW.md`](docs/GIT_WORKFLOW.md) | branching, PR review rules, module ownership, contribution balance |

Summary: **CP / PC-EC**. Bookings live in a single ACID PostgreSQL primary; overlap is prevented by a DB `EXCLUDE` constraint
and row locks; during a partition/DB outage the API returns `503` instead of risking inconsistency. Redis (catalogue cache) and
MinIO (files) are optional, independent failure domains.

## 8. Requirement checklist

| Requirement | Where |
|---|---|
| ≥ 8 functional API requirements | section 4 (21 endpoints) |
| Normalized schema ≥ 6 tables, PK/FK, indexes, constraints | 7 tables – `docs/ERD.md`, `migrations/versions/0001_initial_schema.py` |
| Migrations + seed scripts | Alembic (`migrations/`), `app/seed.py`; run automatically by the `migrate` service |
| CAP/PACELC justification | `docs/ARCHITECTURE.md` §2 |
| Idempotency + concurrency control | `app/services/idempotency.py`, `app/services/bookings.py`, DB constraint |
| Multi-node topology | nginx + 3 API replicas + PostgreSQL + Redis + MinIO (`docker-compose.yml`) |
| AuthN/AuthZ (user vs admin), strict validation | `app/security.py`, `app/deps.py`, `app/schemas.py` |
| Production-grade Dockerfile + compose, one command | `Dockerfile` (multi-stage, non-root, healthcheck), `docker-compose.yml` |
| Unit/integration tests with coverage, fault-injection | section 5–6, 96 % coverage |
| README, OpenAPI, HLD, LLD, ERD | this file, `docs/` |
| Professional Git workflow | `docs/GIT_WORKFLOW.md`, `.github/` (PR template, CI) |

## 9. Configuration

Defaults work out of the box. To override, copy `.env.example` to `.env` (Compose reads it automatically).
Business rules (min/max duration, quota, cancellation notice) are in `app/config.py` and can be set via env vars
(`MAX_ACTIVE_BOOKINGS_PER_USER`, `CANCEL_MIN_NOTICE_MINUTES`, …).

## 10. Project structure

```
app/
  main.py            FastAPI app, error handlers, X-Served-By header
  config.py          settings (env)            database.py   engine/session
  models.py          SQLAlchemy models         schemas.py    Pydantic I/O + validation
  security.py        bcrypt + JWT              deps.py       auth / RBAC dependencies
  cache.py           Redis cache (best effort) storage.py    S3 / MinIO client
  seed.py            idempotent seed data
  domain/booking_rules.py   pure business rules (no I/O)
  services/          bookings.py · idempotency.py · resources.py · users.py
  routers/           auth.py · resources.py · bookings.py · health.py
migrations/          Alembic (schema incl. EXCLUDE constraint)
nginx/nginx.conf     load balancer + failover config
tests/               unit · integration · concurrency · e2e
docs/                architecture, ERD, OpenAPI, git workflow
```

## 11. Troubleshooting

| Symptom | Fix |
|---|---|
| `minio` container exits / `bind source path does not exist` | `minio.license` is missing or is a directory. Put the license **file** in the project root, then `docker compose rm -f minio && docker compose up -d`. `docker compose logs minio` shows license errors. |
| `port is already allocated` | free ports 8080 / 9000 / 9001 or edit the `ports:` mapping in `docker-compose.yml`. |
| `app` or `nginx` not healthy after a minute | `docker compose logs migrate app` – usually Postgres not ready yet; run again. |
| `docker compose` unknown / `deploy.replicas` ignored | upgrade to Docker Compose v2 (≥ 2.20). |
| `/health/ready` says `degraded` | `object_storage: false` → check MinIO license/logs; `redis: false` → `docker compose ps redis`. The API keeps working. |
| Upload works but download link fails in browser | presigned links use `http://localhost:9000`; run the browser on the same machine as Docker, or set `S3_PUBLIC_ENDPOINT` for the `app` service. |
| Start completely fresh | `docker compose down -v && docker compose up --build -d` |
