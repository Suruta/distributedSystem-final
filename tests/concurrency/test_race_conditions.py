"""Real parallel requests against real PostgreSQL: proves the locking/constraint design."""
import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from app.database import engine
from tests.conftest import book, login, make_resource, make_user, slot


def _scalar(sql):
    with engine.connect() as c:
        return c.execute(text(sql)).scalar()


def _parallel(fn, n, workers=10):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, range(n)))


def test_only_one_of_many_racing_users_gets_the_slot(client):
    room, w = make_resource(), slot(72)
    headers = []
    for i in range(12):
        make_user(f"racer{i}@test.kz")
        headers.append(login(client, f"racer{i}@test.kz"))

    results = _parallel(lambda i: book(client, headers[i], room, w), 12)

    codes = sorted(r.status_code for r in results)
    assert codes.count(201) == 1 and codes.count(409) == 11
    assert all(r.json()["code"] == "slot_taken" for r in results if r.status_code == 409)
    assert _scalar("SELECT count(*) FROM bookings") == 1


def test_parallel_retries_with_same_idempotency_key_create_one_booking(client, alice_h):
    room, w, key = make_resource(), slot(72), str(uuid.uuid4())

    results = _parallel(lambda _: book(client, alice_h, room, w, key=key), 10)

    assert {r.status_code for r in results} == {201}
    assert len({r.json()["id"] for r in results}) == 1
    assert sum(r.headers["idempotent-replayed"] == "false" for r in results) == 1   # exactly one executor
    assert _scalar("SELECT count(*) FROM bookings") == 1
    assert _scalar("SELECT count(*) FROM booking_events") == 1


def test_quota_cannot_be_bypassed_by_parallel_requests(client, alice_h):
    room = make_resource()

    results = _parallel(lambda i: book(client, alice_h, room, slot(48 + 2 * i)), 8)

    ok = [r for r in results if r.status_code == 201]
    denied = [r for r in results if r.status_code == 409]
    assert len(ok) == 3 and len(denied) == 5
    assert all(r.json()["code"] == "quota_exceeded" for r in denied)
    assert _scalar("SELECT count(*) FROM bookings") == 3


def test_concurrent_approve_and_cancel_end_in_a_consistent_state(client, alice_h, admin_h):
    room = make_resource("Hall", requires_approval=True)
    booking = book(client, alice_h, room, slot(96)).json()
    url = f"/api/v1/bookings/{booking['id']}"

    def act(i):
        return client.post(f"{url}/approve" if i % 2 == 0 else f"{url}/cancel",
                           headers=admin_h if i % 2 == 0 else alice_h)

    results = _parallel(act, 10)

    assert all(r.status_code in (200, 409) for r in results)        # never a 500
    assert client.get(url, headers=alice_h).json()["status"] == "cancelled"   # cancel always wins eventually
    with engine.connect() as c:
        chain = [r[0] for r in c.execute(
            text("SELECT to_status FROM booking_events WHERE booking_id=:b ORDER BY id"), {"b": booking["id"]})]
    assert chain in (["pending", "cancelled"], ["pending", "confirmed", "cancelled"])  # only legal histories


def test_database_constraint_blocks_overlap_even_without_app_checks(client):
    """Defence in depth: raw SQL bypassing the service layer still cannot double-book."""
    import psycopg.errors
    from sqlalchemy.exc import IntegrityError
    room = make_resource()
    owner = make_user("direct@test.kz")
    insert = text("""INSERT INTO bookings (id, resource_id, user_id, start_time, end_time, status)
                     VALUES (:id, :r, :u, now() + interval '2 days', now() + interval '2 days 1 hour', 'confirmed')""")
    params = lambda: {"id": uuid.uuid4(), "r": room.id, "u": owner.id}
    with engine.begin() as c:
        c.execute(insert, params())
    try:
        with engine.begin() as c:
            c.execute(insert, params())
        raise AssertionError("overlap was accepted")
    except IntegrityError as exc:
        assert isinstance(exc.orig, psycopg.errors.ExclusionViolation)
