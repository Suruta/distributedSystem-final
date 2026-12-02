import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.database import engine
from tests.conftest import book, make_resource, slot


def _count(sql):
    with engine.connect() as c:
        return c.execute(text(sql)).scalar()


def test_create_confirmed_booking(client, alice_h, room):
    r = book(client, alice_h, room, purpose="Study group")
    assert r.status_code == 201
    assert r.json()["status"] == "confirmed" and r.json()["purpose"] == "Study group"
    assert _count("SELECT count(*) FROM booking_events") == 1


def test_overlapping_booking_rejected_even_for_different_users(client, alice_h, bob_h, room):
    w = slot(72, 60)
    assert book(client, alice_h, room, w).status_code == 201
    r = book(client, bob_h, room, w)
    assert r.status_code == 409 and r.json()["code"] == "slot_taken"
    partial = slot(72.5, 60)                                   # overlaps second half
    assert book(client, bob_h, room, partial).json()["code"] == "slot_taken"


def test_back_to_back_bookings_are_allowed(client, alice_h, bob_h, room):
    assert book(client, alice_h, room, slot(72, 60)).status_code == 201
    assert book(client, bob_h, room, slot(73, 60)).status_code == 201   # [start,end) semantics


def test_same_slot_on_different_resources_is_fine(client, alice_h, bob_h):
    a, b = make_resource("A"), make_resource("B")
    w = slot(72)
    assert book(client, alice_h, a, w).status_code == 201
    assert book(client, bob_h, b, w).status_code == 201


def test_cancelled_slot_can_be_rebooked(client, alice_h, bob_h, room):
    w = slot(72)
    b = book(client, alice_h, room, w).json()
    assert client.post(f"/api/v1/bookings/{b['id']}/cancel", headers=alice_h).status_code == 200
    assert book(client, bob_h, room, w).status_code == 201


def test_validation_errors(client, alice_h, room):
    past = {"start_time": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
            "end_time": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}
    assert book(client, alice_h, room, past).status_code == 422
    assert book(client, alice_h, room, slot(48, 5)).status_code == 422          # too short
    assert book(client, alice_h, room, slot(48, 600)).status_code == 422        # too long
    naive = {"start_time": "2030-01-01T10:00:00", "end_time": "2030-01-01T11:00:00"}
    assert book(client, alice_h, room, naive).status_code == 422                # no timezone
    assert book(client, alice_h, room, purpose="x" * 501).status_code == 422
    bad_id = client.post("/api/v1/bookings", json={"resource_id": "nope", **slot()},
                         headers={**alice_h, "Idempotency-Key": "valid-key-123"})
    assert bad_id.status_code == 422
    assert book(client, alice_h, type("R", (), {"id": uuid.uuid4()})).status_code == 404


def test_idempotency_key_header_is_mandatory(client, alice_h, room):
    r = client.post("/api/v1/bookings", json={"resource_id": str(room.id), **slot()}, headers=alice_h)
    assert r.status_code == 422


def test_idempotent_retry_returns_same_booking(client, alice_h, room):
    key = str(uuid.uuid4())
    w = slot()
    first = book(client, alice_h, room, w, key=key)
    again = book(client, alice_h, room, w, key=key)
    assert first.status_code == again.status_code == 201
    assert first.json() == again.json()
    assert first.headers["idempotent-replayed"] == "false"
    assert again.headers["idempotent-replayed"] == "true"
    assert _count("SELECT count(*) FROM bookings") == 1


def test_idempotency_key_reuse_with_different_body_is_rejected(client, alice_h, room):
    key = str(uuid.uuid4())
    assert book(client, alice_h, room, slot(48), key=key).status_code == 201
    r = book(client, alice_h, room, slot(96), key=key)
    assert r.status_code == 422 and r.json()["code"] == "idempotency_key_reused"


def test_idempotency_keys_are_scoped_per_user(client, alice_h, bob_h):
    a, b = make_resource("A"), make_resource("B")
    key = "shared-key-12345"
    assert book(client, alice_h, a, key=key).status_code == 201
    r = book(client, bob_h, b, key=key)
    assert r.status_code == 201 and r.headers["idempotent-replayed"] == "false"


def test_failed_request_does_not_burn_idempotency_key(client, alice_h, bob_h, room):
    w = slot(72)
    book(client, alice_h, room, w)
    key = str(uuid.uuid4())
    assert book(client, bob_h, room, w, key=key).status_code == 409
    assert _count("SELECT count(*) FROM idempotency_keys WHERE key = '%s'" % key) == 0


def test_per_user_active_booking_quota(client, alice_h):
    room = make_resource()
    for i in range(3):
        assert book(client, alice_h, room, slot(48 + i * 2)).status_code == 201
    r = book(client, alice_h, room, slot(60))
    assert r.status_code == 409 and r.json()["code"] == "quota_exceeded"


def test_approval_workflow(client, alice_h, admin_h):
    room = make_resource("Hall", requires_approval=True)
    b = book(client, alice_h, room).json()
    assert b["status"] == "pending"
    url = f"/api/v1/bookings/{b['id']}"
    assert client.post(f"{url}/approve", headers=alice_h).status_code == 403     # users cannot approve
    ok = client.post(f"{url}/approve", json={"note": "ok"}, headers=admin_h)
    assert ok.status_code == 200 and ok.json()["status"] == "confirmed"
    assert client.post(f"{url}/approve", headers=admin_h).status_code == 200      # idempotent
    assert client.post(f"{url}/reject", headers=admin_h).status_code == 409       # confirmed -> rejected illegal


def test_rejected_booking_frees_the_slot(client, alice_h, bob_h, admin_h):
    room = make_resource("Hall", requires_approval=True)
    w = slot(72)
    b = book(client, alice_h, room, w).json()
    assert book(client, bob_h, room, w).status_code == 409      # pending still holds the slot
    assert client.post(f"/api/v1/bookings/{b['id']}/reject", headers=admin_h).status_code == 200
    assert book(client, bob_h, room, w).status_code == 201


def test_cancellation_rules(client, alice_h, bob_h, admin_h, room):
    soon = book(client, alice_h, room, slot(0.5, 30)).json()                      # starts in 30 min
    assert client.post(f"/api/v1/bookings/{soon['id']}/cancel", headers=alice_h).status_code == 403
    assert client.post(f"/api/v1/bookings/{soon['id']}/cancel", headers=admin_h).status_code == 200

    later = book(client, alice_h, room, slot(96)).json()
    assert client.post(f"/api/v1/bookings/{later['id']}/cancel", headers=bob_h).status_code == 404
    c = client.post(f"/api/v1/bookings/{later['id']}/cancel", json={"note": "sick"}, headers=alice_h)
    assert c.status_code == 200 and c.json()["status"] == "cancelled"
    assert client.post(f"/api/v1/bookings/{later['id']}/cancel", headers=alice_h).status_code == 200  # repeat = no-op
    assert _count("SELECT count(*) FROM booking_events WHERE to_status='cancelled'") == 2


def test_booking_visibility_rbac(client, alice_h, bob_h, admin_h, room):
    b = book(client, alice_h, room).json()
    assert client.get(f"/api/v1/bookings/{b['id']}", headers=alice_h).status_code == 200
    assert client.get(f"/api/v1/bookings/{b['id']}", headers=bob_h).status_code == 404
    assert client.get(f"/api/v1/bookings/{b['id']}", headers=admin_h).status_code == 200
    assert client.get("/api/v1/bookings", headers=bob_h).json()["total"] == 0
    assert client.get("/api/v1/bookings", headers=admin_h).json()["total"] == 1


def test_booking_list_filters(client, alice_h, admin_h):
    a, b = make_resource("A", requires_approval=True), make_resource("B")
    book(client, alice_h, a, slot(48))
    book(client, alice_h, b, slot(50))
    listing = lambda **p: client.get("/api/v1/bookings", params=p, headers=alice_h).json()
    assert listing()["total"] == 2
    assert listing(status="pending")["total"] == 1
    assert listing(resource_id=str(b.id))["total"] == 1
    assert listing(limit=1)["items"].__len__() == 1
    assert listing(start_to=slot(49)["start_time"])["total"] == 1
    assert client.get("/api/v1/bookings", params={"status": "bogus"}, headers=alice_h).status_code == 422
