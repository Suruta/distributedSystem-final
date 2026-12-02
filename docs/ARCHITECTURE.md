# Architecture & Distributed-Systems Design

Domain: **Campus Resource Booking** – students reserve rooms, labs and equipment; admins manage
resources and approve bookings. The domain has a classic concurrency hazard (two people booking the
same room at the same time), which makes it a good vehicle for the course topics.

> Diagrams are written in [Mermaid](https://mermaid.js.org/) and render natively on GitHub/GitLab and in
> VS Code (Markdown Preview Mermaid extension). ERD: [`ERD.md`](ERD.md).

## 1. High-Level Design (HLD)

```mermaid
flowchart LR
    client([Browser / Swagger / curl])
    subgraph docker["docker compose network"]
        nginx["nginx :8080<br/>load balancer<br/>retry on failure"]
        subgraph replicas["stateless API replicas (x3)"]
            a1["app #1<br/>FastAPI"]
            a2["app #2<br/>FastAPI"]
            a3["app #3<br/>FastAPI"]
        end
        pg[("PostgreSQL 16<br/>source of truth<br/>ACID + constraints")]
        redis[("Redis 7<br/>read cache<br/>(optional)")]
        minio[("MinIO AIStor<br/>S3 object storage<br/>photos / PDFs")]
        migrate["migrate (one-shot)<br/>Alembic + seed"]
    end
    client -->|HTTP| nginx
    nginx --> a1 & a2 & a3
    a1 & a2 & a3 -->|SQL| pg
    a1 & a2 & a3 -->|cache get/set| redis
    a1 & a2 & a3 -->|put / delete| minio
    client -.->|presigned GET :9000| minio
    migrate -->|DDL + seed| pg
```

| Component | Role | State | Failure impact |
|---|---|---|---|
| nginx | Round-robin LB, retries failed requests on another replica | none | single entry point (scale with a 2nd LB / keepalived in prod) |
| app x3 | FastAPI business logic, RBAC, validation | none (stateless) | any replica can die; others continue |
| PostgreSQL | Users, resources, bookings, audit, idempotency keys | **authoritative** | writes refused (503) – consistency first |
| Redis | Cache of resource catalogue reads | derived, disposable | slower reads only (degraded) |
| MinIO | Resource photos / PDFs (S3 API, presigned downloads) | blobs | uploads 503; bookings unaffected |

## 2. CAP / PACELC justification

**Classification: CP for booking data, PC/EC under PACELC.**

* **Under a Partition (P) → choose Consistency (C).** If an API replica cannot reach PostgreSQL
  (network partition or DB down) it answers **`503` + `Retry-After`** instead of serving data from a
  cache or accepting writes that might conflict. A double-booked room is a *correctness* failure; a
  few seconds of unavailability is not. Because the API is stateless, partitions that cut off only
  *some* replicas are invisible to clients: nginx fails over to a healthy replica.
* **Else (E), normal operation → choose Consistency over Latency (EC).** Every write is a synchronous
  ACID transaction on the primary; reads of bookings/availability always go to the primary (never cached).
  We pay a few ms of latency for linearizable behaviour on the data that matters.
* **Deliberate AP exception (EL) – the resource catalogue only.** `GET /resources[...]` is cached in Redis
  (TTL 30 s, plus O(1) version-bump invalidation on every admin write). Bookings do not depend on the
  cached copy (they lock and re-read the row in PostgreSQL), so staleness cannot cause a wrong booking.
  If Redis is down the cache is bypassed (graceful degradation, `/health/ready` → `degraded`).
* **Object storage:** S3 semantics are strongly consistent per object. Metadata lives in PostgreSQL; blob
  and row are kept consistent by *write blob → write row → delete blob if the row write fails*.

| Data | Store | Mode | Reason |
|---|---|---|---|
| bookings, users, idempotency keys | PostgreSQL | CP | correctness (no double booking, exactly-once) |
| resource catalogue reads | Redis over PostgreSQL | AP-leaning (≤30 s stale) | latency; harmless staleness |
| photos / PDFs | MinIO | CP per object | non-critical, independent failure domain |

## 3. Concurrency control

Isolation level is PostgreSQL's default **READ COMMITTED**, strengthened with *targeted* locks and a
database constraint rather than blanket SERIALIZABLE (which would force retry loops on serialization
failures and abort unrelated transactions).

| Hazard | Mechanism | Proven by test |
|---|---|---|
| Two users book overlapping slots | `EXCLUDE USING gist (resource_id WITH =, tstzrange(start,end,'[)') WITH &&) WHERE status IN ('pending','confirmed')` – enforced by the DB for every replica | `test_only_one_of_many_racing_users_gets_the_slot`, `test_database_constraint_blocks_overlap_even_without_app_checks` |
| Quota (max 3 active bookings) bypassed by parallel requests | `SELECT … FROM users … FOR NO KEY UPDATE` serialises one user's booking creations | `test_quota_cannot_be_bypassed_by_parallel_requests` |
| Resource deactivated mid-booking | `SELECT … FOR SHARE` on the resource row | – (covered by design) |
| approve / reject / cancel race | `SELECT … FOR UPDATE` on the booking row + state machine (`domain/booking_rules.py`) | `test_concurrent_approve_and_cancel_end_in_a_consistent_state` |
| Duplicate e-mail registration | `UNIQUE(email)` is the arbiter (no check-then-insert race) | `test_duplicate_email_conflict` |

**Lock ordering** is fixed (user → idempotency row → resource → booking) to rule out deadlocks. A real
deadlock (FK `KEY SHARE` on the user row followed by `FOR UPDATE`) was found by the concurrency
tests while building this project and fixed by taking the user lock *first* (`FOR NO KEY UPDATE`).

## 4. Idempotency (safe retries)

`POST /bookings` **requires** an `Idempotency-Key` header (client-generated UUID).

1. In one DB transaction: lock user → `INSERT INTO idempotency_keys … ON CONFLICT DO NOTHING`.
2. **Inserted** → we own the key; run the business logic; store `(status_code, response_body)` on the key row; `COMMIT`
   (booking + audit event + key + response become visible *atomically*).
3. **Conflict** → the key exists. If the request fingerprint (SHA-256 of body) differs → `422 idempotency_key_reused`;
   otherwise **replay the stored response** with `Idempotent-Replayed: true`. A concurrent duplicate blocks on the unique
   index until the first transaction finishes, then replays.
4. Any failure → whole transaction rolls back, the key is **not** consumed, the retry simply runs again.

Consequences: *exactly-once effect* under client timeouts, lost responses, node crashes after commit, and
nginx's automatic retry of POSTs to another replica. State transitions (`cancel/approve/reject`) are naturally idempotent
(repeating the action on a booking already in the target state is a 200 no-op).

## 5. Failure matrix

| Failure | Behaviour | Test |
|---|---|---|
| API replica killed mid-traffic | nginx retries on another replica; clients' retries use same key → no loss, no duplicates | `tests/e2e::test_killing_a_replica_under_load…` |
| Replica crashes before COMMIT | transaction rolled back, key not burned, retry succeeds | `test_crash_before_commit_leaves_no_trace_and_retry_succeeds` |
| Response lost after COMMIT (client timeout) | retry replays stored response | `test_lost_response_after_commit_is_replayed_not_duplicated` |
| DB down / restarting | `503 database_unavailable` + `Retry-After`, fast fail; recovers automatically (`pool_pre_ping`) | `test_database_outage_gives_503_then_recovers`, `tests/e2e::test_postgres_outage…` |
| DB connection killed mid-transaction | rollback, 5xx, retry OK | `test_connection_killed_mid_transaction_is_safe` |
| Redis down | cache bypassed, everything works | `test_redis_outage_degrades_to_database_reads`, `tests/e2e::test_redis_outage…` |
| MinIO down | upload → `503`; no orphan metadata; rest of API unaffected | `test_storage_outage_returns_503_and_leaves_no_metadata` |
| DB fails after blob upload | compensating delete of the blob | `test_db_failure_after_upload_deletes_orphan_blob` |

## 6. Low-Level Design (LLD)

### 6.1 Layered structure

```mermaid
classDiagram
    direction LR
    class Router {
      <<FastAPI routers>>
      auth, resources, bookings, health
      +validate input (Pydantic)
      +enforce RBAC (Depends)
    }
    class Deps {
      <<deps.py>>
      current_user() JWT -> User
      require_admin()
    }
    class BookingService {
      create_booking(db,user,data,key)
      cancel() approve() reject()
      list_bookings() get_booking()
    }
    class ResourceService {
      create/update/list/get_resource()
      availability()
      add_file() list_files()
    }
    class IdempotencyService {
      begin(db,user,key,fingerprint) Replay?
      complete(db,user,key,status,body)
    }
    class BookingRules {
      <<pure functions>>
      validate_window()
      ensure_transition()
      ensure_cancellable()
      initial_status()
    }
    class Cache {
      get() set() invalidate_resources()
    }
    class ObjectStorage {
      <<interface>>
      put() delete() presigned_url() ping()
    }
    class S3Storage
    class Models {
      <<SQLAlchemy>>
      User Building Resource ResourceFile
      Booking BookingEvent IdempotencyKey
    }
    Router --> Deps
    Router --> BookingService
    Router --> ResourceService
    BookingService --> IdempotencyService
    BookingService --> BookingRules
    BookingService --> Models
    ResourceService --> Cache
    ResourceService --> ObjectStorage
    ResourceService --> Models
    ObjectStorage <|.. S3Storage
    Cache ..> Redis
    S3Storage ..> MinIO
    Models ..> PostgreSQL
```

### 6.2 Sequence – create booking (with retry)

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    participant N as nginx
    participant A as API replica
    participant P as PostgreSQL

    C->>N: POST /bookings (JWT, Idempotency-Key K)
    N->>A: forward
    A->>A: verify JWT, validate body
    A->>P: BEGIN; lock user (FOR NO KEY UPDATE)
    A->>P: INSERT idempotency_keys(K) ON CONFLICT DO NOTHING
    alt K already stored (retry)
        P-->>A: conflict -> stored response
        A-->>C: 201 same body, Idempotent-Replayed: true
    else new key
        A->>P: lock resource (FOR SHARE); count active bookings (quota)
        A->>P: INSERT booking (EXCLUDE constraint checks overlap)
        alt overlap
            P-->>A: ExclusionViolation
            A->>P: ROLLBACK
            A-->>C: 409 slot_taken
        else free
            A->>P: INSERT booking_event; UPDATE key SET response; COMMIT
            A-->>C: 201 booking
        end
    end
    Note over C,A: Replica dies / response lost -> client retries with the SAME key,<br/>nginx may route to another replica -> replayed, never duplicated
```

### 6.3 Booking state machine

```mermaid
stateDiagram-v2
    [*] --> pending: resource.requires_approval
    [*] --> confirmed: auto-approved resource
    pending --> confirmed: admin approve
    pending --> rejected: admin reject
    pending --> cancelled: owner (>=60 min before start) / admin
    confirmed --> cancelled: owner (>=60 min before start) / admin
    rejected --> [*]
    cancelled --> [*]
```
`pending` and `confirmed` hold the slot; `rejected` / `cancelled` release it (constraint is partial).

## 7. Security

* **Authentication:** JWT (HS256, 60 min), bcrypt password hashes; the user row is re-loaded on every request, so
  disabling an account takes effect immediately.
* **Authorization (RBAC):** `user` and `admin`. Admin-only: create/update/deactivate resources & buildings, upload files,
  approve/reject. Users only see their own bookings (other users' bookings return 404, not 403, to avoid existence leaks).
  Role cannot be chosen at registration.
* **Validation:** Pydantic schemas (lengths, enums, e-mail, password strength, tz-aware datetimes, pagination bounds),
  upload whitelist + size limit, LIKE-wildcard escaping, parameterised SQL only.

## 8. Known limitations / next steps

* PostgreSQL is a single primary (SPOF for writes – by design CP). Production path: Patroni/Stolon streaming replication
  with synchronous commit, or CockroachDB (the `EXCLUDE` constraint would be replaced by a slot-per-interval unique key).
* Idempotency rows are never purged; add a nightly job: `DELETE FROM idempotency_keys WHERE created_at < now() - interval '48 hours'`.
* HS256 secret must be supplied via secrets management in production; no rate limiting / refresh tokens.
