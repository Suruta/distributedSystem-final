"""Initial schema: users, buildings, resources, files, bookings, events, idempotency.

Revision ID: 0001
Revises:
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.execute("""
    CREATE TABLE users (
        id            UUID PRIMARY KEY,
        email         VARCHAR(255) NOT NULL UNIQUE,
        full_name     VARCHAR(120) NOT NULL,
        password_hash VARCHAR(100) NOT NULL,
        role          VARCHAR(10)  NOT NULL DEFAULT 'user',
        is_active     BOOLEAN      NOT NULL DEFAULT TRUE,
        created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
        CONSTRAINT ck_users_role CHECK (role IN ('user','admin'))
    )""")

    op.execute("""
    CREATE TABLE buildings (
        id      SERIAL PRIMARY KEY,
        name    VARCHAR(120) NOT NULL UNIQUE,
        address VARCHAR(255)
    )""")

    op.execute("""
    CREATE TABLE resources (
        id                UUID PRIMARY KEY,
        building_id       INTEGER      NOT NULL REFERENCES buildings(id),
        name              VARCHAR(120) NOT NULL,
        type              VARCHAR(20)  NOT NULL,
        capacity          INTEGER      NOT NULL,
        description       TEXT,
        requires_approval BOOLEAN      NOT NULL DEFAULT FALSE,
        is_active         BOOLEAN      NOT NULL DEFAULT TRUE,
        created_at        TIMESTAMPTZ  NOT NULL DEFAULT now(),
        CONSTRAINT uq_resources_building_name UNIQUE (building_id, name),
        CONSTRAINT ck_resources_capacity CHECK (capacity > 0),
        CONSTRAINT ck_resources_type CHECK (type IN ('room','lab','equipment'))
    )""")
    op.execute("CREATE INDEX ix_resources_building_id ON resources (building_id)")
    op.execute("CREATE INDEX ix_resources_type_capacity ON resources (type, capacity)")

    op.execute("""
    CREATE TABLE resource_files (
        id           UUID PRIMARY KEY,
        resource_id  UUID         NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
        object_key   VARCHAR(300) NOT NULL UNIQUE,
        filename     VARCHAR(200) NOT NULL,
        content_type VARCHAR(100) NOT NULL,
        size_bytes   BIGINT       NOT NULL,
        uploaded_by  UUID         NOT NULL REFERENCES users(id),
        created_at   TIMESTAMPTZ  NOT NULL DEFAULT now()
    )""")
    op.execute("CREATE INDEX ix_resource_files_resource_id ON resource_files (resource_id)")

    op.execute("""
    CREATE TABLE bookings (
        id          UUID PRIMARY KEY,
        resource_id UUID        NOT NULL REFERENCES resources(id),
        user_id     UUID        NOT NULL REFERENCES users(id),
        start_time  TIMESTAMPTZ NOT NULL,
        end_time    TIMESTAMPTZ NOT NULL,
        status      VARCHAR(12) NOT NULL,
        purpose     VARCHAR(500),
        created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT ck_bookings_time_order CHECK (end_time > start_time),
        CONSTRAINT ck_bookings_status
            CHECK (status IN ('pending','confirmed','rejected','cancelled')),
        -- Core concurrency guarantee: two ACTIVE bookings of one resource can never overlap,
        -- no matter how many app replicas race. [start, end) so back-to-back slots are fine.
        CONSTRAINT ex_bookings_no_overlap EXCLUDE USING gist (
            resource_id WITH =,
            tstzrange(start_time, end_time, '[)') WITH &&
        ) WHERE (status IN ('pending','confirmed'))
    )""")
    op.execute("CREATE INDEX ix_bookings_user_start ON bookings (user_id, start_time)")
    op.execute("CREATE INDEX ix_bookings_resource_start ON bookings (resource_id, start_time)")
    op.execute("CREATE INDEX ix_bookings_status ON bookings (status)")

    op.execute("""
    CREATE TABLE booking_events (
        id          BIGSERIAL PRIMARY KEY,
        booking_id  UUID        NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
        actor_id    UUID        NOT NULL REFERENCES users(id),
        from_status VARCHAR(12),
        to_status   VARCHAR(12) NOT NULL,
        note        VARCHAR(500),
        created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    )""")
    op.execute("CREATE INDEX ix_booking_events_booking_id ON booking_events (booking_id)")

    op.execute("""
    CREATE TABLE idempotency_keys (
        user_id       UUID         NOT NULL REFERENCES users(id),
        key           VARCHAR(128) NOT NULL,
        request_hash  VARCHAR(64)  NOT NULL,
        status_code   INTEGER,
        response_body JSONB,
        created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
        PRIMARY KEY (user_id, key)
    )""")


def downgrade() -> None:
    for table in ("idempotency_keys", "booking_events", "bookings",
                  "resource_files", "resources", "buildings", "users"):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
