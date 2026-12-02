# Entity-Relationship Diagram

Schema is in **3NF**: every non-key attribute depends on the key, the whole key and nothing but the key
(e.g. building data lives in `buildings`, not repeated in `resources`; file metadata in `resource_files`;
state history in `booking_events`; no derived/transitive columns). DDL: [`migrations/versions/0001_initial_schema.py`](../migrations/versions/0001_initial_schema.py).

```mermaid
erDiagram
    USERS ||--o{ BOOKINGS : makes
    USERS ||--o{ BOOKING_EVENTS : performs
    USERS ||--o{ RESOURCE_FILES : uploads
    USERS ||--o{ IDEMPOTENCY_KEYS : owns
    BUILDINGS ||--o{ RESOURCES : contains
    RESOURCES ||--o{ BOOKINGS : "is booked in"
    RESOURCES ||--o{ RESOURCE_FILES : has
    BOOKINGS ||--o{ BOOKING_EVENTS : "audited by"

    USERS {
        uuid id PK
        varchar email UK
        varchar full_name
        varchar password_hash
        varchar role "CHECK user|admin"
        boolean is_active
        timestamptz created_at
    }
    BUILDINGS {
        serial id PK
        varchar name UK
        varchar address
    }
    RESOURCES {
        uuid id PK
        int building_id FK
        varchar name "UNIQUE(building_id,name)"
        varchar type "CHECK room|lab|equipment"
        int capacity "CHECK > 0"
        text description
        boolean requires_approval
        boolean is_active
        timestamptz created_at
    }
    RESOURCE_FILES {
        uuid id PK
        uuid resource_id FK
        varchar object_key UK "S3 key"
        varchar filename
        varchar content_type
        bigint size_bytes
        uuid uploaded_by FK
        timestamptz created_at
    }
    BOOKINGS {
        uuid id PK
        uuid resource_id FK
        uuid user_id FK
        timestamptz start_time
        timestamptz end_time "CHECK end > start"
        varchar status "CHECK pending|confirmed|rejected|cancelled"
        varchar purpose
        timestamptz created_at
        timestamptz updated_at
    }
    BOOKING_EVENTS {
        bigserial id PK
        uuid booking_id FK
        uuid actor_id FK
        varchar from_status
        varchar to_status
        varchar note
        timestamptz created_at
    }
    IDEMPOTENCY_KEYS {
        uuid user_id PK,FK
        varchar key PK
        varchar request_hash
        int status_code
        jsonb response_body
        timestamptz created_at
    }
```

## Integrity constraints & indexes

| Table | Constraint / index | Purpose |
|---|---|---|
| bookings | `EXCLUDE USING gist (resource_id WITH =, tstzrange(start_time,end_time,'[)') WITH &&) WHERE status IN ('pending','confirmed')` | **no double booking**, atomic across replicas (needs `btree_gist`) |
| bookings | `CHECK (end_time > start_time)`, `CHECK (status IN …)` | domain integrity |
| bookings | `ix_bookings_user_start`, `ix_bookings_resource_start`, `ix_bookings_status` | "my bookings", availability, admin filters |
| resources | `UNIQUE (building_id, name)`, `CHECK (capacity > 0)`, `ix_resources_type_capacity` | no duplicates, filtered listing |
| users | `UNIQUE (email)`, `CHECK (role IN ('user','admin'))` | identity, RBAC |
| idempotency_keys | `PRIMARY KEY (user_id, key)` | exactly-once arbiter |
| booking_events | FK `ON DELETE CASCADE`, `ix_booking_events_booking_id` | audit trail |
| resource_files | FK `ON DELETE CASCADE`, `UNIQUE (object_key)` | blob metadata |
