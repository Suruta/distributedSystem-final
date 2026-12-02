"""Fault injection against the REAL docker-compose stack (nginx + 3 replicas + Postgres + Redis).

    docker compose up -d --build
    E2E=1 pytest tests/e2e -v            (see README, section "Fault-injection tests")
"""
import os
import random
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
import requests

from tests.e2e import chaos

pytestmark = pytest.mark.skipif(not os.environ.get("E2E"), reason="set E2E=1 with the stack running")

BASE = os.environ.get("BASE_URL", "http://localhost:8080")
API = f"{BASE}/api/v1"
ADMIN = (os.environ.get("ADMIN_EMAIL", "admin@campus.kz"), os.environ.get("ADMIN_PASSWORD", "Admin12345"))


def _login(email, password):
    r = requests.post(f"{API}/auth/login", data={"username": email, "password": password}, timeout=10)
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _new_user():
    email = f"e2e-{uuid.uuid4().hex[:10]}@test.kz"
    requests.post(f"{API}/auth/register", timeout=10,
                  json={"email": email, "full_name": "E2E User", "password": "Passw0rd123"}).raise_for_status()
    return _login(email, "Passw0rd123")


@pytest.fixture(scope="module")
def admin():
    return _login(*ADMIN)


@pytest.fixture
def resource(admin):
    """A fresh resource per test so runs never collide."""
    building = requests.get(f"{API}/buildings", headers=admin, timeout=10).json()[0]["id"]
    r = requests.post(f"{API}/resources", headers=admin, timeout=10, json={
        "building_id": building, "name": f"E2E Room {uuid.uuid4().hex[:8]}", "type": "room", "capacity": 10})
    r.raise_for_status()
    return r.json()["id"]


def _window(resource_slot: int, day_offset: int):
    start = (datetime.now(timezone.utc) + timedelta(days=day_offset)).replace(hour=0, minute=0, second=0, microsecond=0)
    start += timedelta(hours=resource_slot)
    return {"start_time": start.isoformat(), "end_time": (start + timedelta(hours=1)).isoformat()}


def robust_post(headers, body, key, deadline=45):
    """What a well-behaved client does: retry the SAME request (same Idempotency-Key)."""
    stop = time.time() + deadline
    attempts = 0
    while True:
        attempts += 1
        try:
            r = requests.post(f"{API}/bookings", json=body, timeout=5,
                              headers={**headers, "Idempotency-Key": key})
            if r.status_code not in (500, 502, 503, 504):
                return r, attempts
        except requests.RequestException:
            pass
        if time.time() > stop:
            raise TimeoutError("request never succeeded")
        time.sleep(0.3)


def _booking_count(admin, resource_id):
    r = requests.get(f"{API}/bookings", params={"resource_id": resource_id, "limit": 100}, headers=admin, timeout=10)
    r.raise_for_status()
    return r.json()["total"], [b["id"] for b in r.json()["items"]]


def test_killing_a_replica_under_load_loses_and_duplicates_nothing(admin, resource):
    ids = chaos.replicas()
    assert len(ids) >= 2, "need at least 2 replicas (docker compose up --scale app=3)"
    users = [_new_user() for _ in range(6)]
    day = random.randint(30, 300)
    jobs = [(u, _window(u_idx * 3 + j, day), str(uuid.uuid4()))
            for u_idx, u in enumerate(users) for j in range(3)]           # 18 distinct, non-overlapping slots

    served_by, results = set(), []

    def worker(job):
        headers, window, key = job
        time.sleep(random.uniform(0, 3))                                  # spread load across the failure
        r, attempts = robust_post(headers, {"resource_id": resource, **window}, key)
        served_by.add(r.headers.get("X-Served-By"))
        return r

    victim = ids[0]
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(worker, j) for j in jobs]
        time.sleep(1.0)
        chaos.kill(victim)                                                # node crash mid-traffic
        time.sleep(2.5)
        chaos.start(victim)                                               # node comes back
        results = [f.result(timeout=90) for f in futures]

    assert all(r.status_code == 201 for r in results), [r.status_code for r in results]
    assert len({r.json()["id"] for r in results}) == 18                   # no booking lost or merged
    total, _ = _booking_count(admin, resource)
    assert total == 18                                                    # exactly once: no duplicates
    assert len(served_by) >= 2                                            # the LB really spread the load

    seen = set()
    chaos.wait_until(lambda: seen.update(
        requests.get(f"{BASE}/health", timeout=3).headers["X-Served-By"] for _ in range(30)) or len(seen) >= len(ids),
        what="restarted replica to rejoin the pool")


def test_postgres_outage_is_cp_safe_503_then_exactly_once(admin, resource):
    user = _new_user()
    key, body = str(uuid.uuid4()), {"resource_id": resource, **_window(1, random.randint(30, 300))}
    chaos.stop_service("postgres")
    try:
        t0 = time.time()
        down = requests.post(f"{API}/bookings", json=body, headers={**user, "Idempotency-Key": key}, timeout=20)
        assert down.status_code in (401, 503)                             # refuses instead of guessing (CP)
        assert time.time() - t0 < 15                                      # fails fast, no hanging
        assert requests.get(f"{BASE}/health/ready", timeout=10).status_code == 503
    finally:
        chaos.start_service("postgres")
    chaos.wait_until(lambda: requests.get(f"{BASE}/health/ready", timeout=5).status_code in (200,),
                     timeout=90, what="database recovery")

    r, _ = robust_post(user, body, key)
    assert r.status_code == 201
    r2, _ = robust_post(user, body, key)
    assert r2.json()["id"] == r.json()["id"] and r2.headers["Idempotent-Replayed"] == "true"
    assert _booking_count(admin, resource)[0] == 1


def test_redis_outage_degrades_but_serves(admin, resource):
    user = _new_user()
    chaos.stop_service("redis")
    try:
        assert requests.get(f"{API}/resources", headers=user, timeout=10).status_code == 200
        assert requests.get(f"{API}/resources/{resource}", headers=user, timeout=10).status_code == 200
        r, _ = robust_post(user, {"resource_id": resource, **_window(2, random.randint(30, 300))}, str(uuid.uuid4()))
        assert r.status_code == 201
        ready = requests.get(f"{BASE}/health/ready", timeout=10).json()
        assert ready["status"] == "degraded" and ready["dependencies"]["redis"] is False
    finally:
        chaos.start_service("redis")
