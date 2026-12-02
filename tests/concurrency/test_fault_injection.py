"""Failure injection: crashes, DB outages, cache and storage outages, followed by safe retries."""
import redis
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.cache import Cache, get_cache
from app.database import engine
from app.main import app
from app.services import idempotency
from tests.conftest import book, make_resource, slot


def _scalar(sql):
    with engine.connect() as c:
        return c.execute(text(sql)).scalar()


def test_crash_before_commit_leaves_no_trace_and_retry_succeeds(client, alice_h, monkeypatch):
    """Server dies after inserting the booking but before COMMIT -> everything rolls back."""
    room, w, key = make_resource(), slot(), "crash-key-123456"
    real = idempotency.complete
    monkeypatch.setattr(idempotency, "complete", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("node crashed")))

    assert book(client, alice_h, room, w, key=key).status_code == 500
    assert _scalar("SELECT count(*) FROM bookings") == 0
    assert _scalar("SELECT count(*) FROM idempotency_keys") == 0     # key not burned

    monkeypatch.setattr(idempotency, "complete", real)               # node restarts
    retry = book(client, alice_h, room, w, key=key)
    assert retry.status_code == 201 and retry.headers["idempotent-replayed"] == "false"
    assert _scalar("SELECT count(*) FROM bookings") == 1


def test_lost_response_after_commit_is_replayed_not_duplicated(client, alice_h):
    """Client timed out although the server committed -> retry must not create a 2nd booking."""
    room, w, key = make_resource(), slot(), "timeout-key-12345"
    first = book(client, alice_h, room, w, key=key)                  # response 'lost' on the wire
    retry = book(client, alice_h, room, w, key=key)
    assert retry.json()["id"] == first.json()["id"]
    assert _scalar("SELECT count(*) FROM bookings") == 1


def test_database_outage_gives_503_then_recovers(client, alice_h, monkeypatch):
    room, w, key = make_resource(), slot(), "dbdown-key-12345"
    calls = {"n": 0}
    real = idempotency.begin

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))
        return real(*a, **k)

    monkeypatch.setattr(idempotency, "begin", flaky)
    down = book(client, alice_h, room, w, key=key)
    assert down.status_code == 503 and down.json()["code"] == "database_unavailable"
    assert down.headers["retry-after"]
    assert book(client, alice_h, room, w, key=key).status_code == 201     # client retries
    assert _scalar("SELECT count(*) FROM bookings") == 1


def test_connection_killed_mid_transaction_is_safe(client, alice_h, monkeypatch):
    """Terminate our own backend connection right after the insert (like a DB failover)."""
    room, w, key = make_resource(), slot(), "kill-key-1234567"
    real = idempotency.complete

    def kill_then_complete(db, *a, **k):
        db.flush()
        pid = db.execute(text("SELECT pg_backend_pid()")).scalar()
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as other:
            other.execute(text("SELECT pg_terminate_backend(:p)"), {"p": pid})
        return real(db, *a, **k)

    monkeypatch.setattr(idempotency, "complete", kill_then_complete)
    assert book(client, alice_h, room, w, key=key).status_code in (500, 503)
    assert _scalar("SELECT count(*) FROM bookings") == 0

    monkeypatch.setattr(idempotency, "complete", real)
    assert book(client, alice_h, room, w, key=key).status_code == 201     # pool_pre_ping heals the pool
    assert _scalar("SELECT count(*) FROM bookings") == 1


class _DeadRedis:
    def __getattr__(self, _):
        def boom(*a, **k):
            raise redis.ConnectionError("redis down")
        return boom


def test_redis_outage_degrades_to_database_reads(client, alice_h):
    room = make_resource("Cached")
    app.dependency_overrides[get_cache] = lambda: Cache(_DeadRedis())
    try:
        assert client.get(f"/api/v1/resources/{room.id}", headers=alice_h).status_code == 200
        assert client.get("/api/v1/resources", headers=alice_h).json()["total"] == 1
        assert book(client, alice_h, room).status_code == 201             # writes unaffected
        ready = client.get("/health/ready").json()
        assert ready["status"] == "degraded" and ready["dependencies"]["redis"] is False
    finally:
        app.dependency_overrides.pop(get_cache, None)


def test_db_failure_after_upload_deletes_orphan_blob(client, admin_h, storage, monkeypatch):
    from sqlalchemy.orm import Session
    room = make_resource()
    original = Session.commit
    state = {"armed": True}

    def failing_commit(self):
        if state["armed"]:
            state["armed"] = False
            raise RuntimeError("db died during commit")
        return original(self)

    monkeypatch.setattr(Session, "commit", failing_commit)
    r = client.post(f"/api/v1/resources/{room.id}/files", headers=admin_h,
                    files={"file": ("a.png", b"\x89PNG" + b"0" * 20, "image/png")})
    assert r.status_code == 500
    assert storage.objects == {}                                          # compensating delete ran
    assert _scalar("SELECT count(*) FROM resource_files") == 0


def test_db_outage_during_authentication_is_503_not_401(client, alice_h, monkeypatch):
    """Regression: a DB failure while loading the user must not masquerade as 'invalid token'."""
    from sqlalchemy.orm import Session
    monkeypatch.setattr(Session, "get", lambda *a, **k: (_ for _ in ()).throw(
        OperationalError("SELECT", {}, Exception("connection refused"))))
    r = client.get("/api/v1/auth/me", headers=alice_h)
    assert r.status_code == 503 and r.json()["code"] == "database_unavailable"
