"""Test harness: real PostgreSQL (the EXCLUDE constraint and row locks must be exercised),
fake Redis / fake S3. The schema is built by the real Alembic migration."""
import os
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

TEST_DB_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://bookings:bookings@localhost:5432/bookings_test")
os.environ["DATABASE_URL"] = TEST_DB_URL          # must precede any `import app...`
os.environ["REDIS_URL"] = ""
os.environ["BCRYPT_ROUNDS"] = "4"
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret-32"

import fakeredis  # noqa: E402
import psycopg  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.cache import Cache, get_cache  # noqa: E402
from app.database import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Building, Resource, User  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.storage import get_storage  # noqa: E402


class FakeStorage:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.fail_put = False

    def put(self, key, data, content_type):
        if self.fail_put:
            from app.errors import ServiceUnavailable
            raise ServiceUnavailable("Object storage is unavailable, please retry")
        self.objects[key] = data

    def delete(self, key):
        self.objects.pop(key, None)

    def presigned_url(self, key):
        return f"http://s3.test/{key}?sig=x"

    def ping(self):
        return True


def _create_test_database() -> None:
    url = urlparse(TEST_DB_URL.replace("+psycopg", ""))
    dbname = url.path.lstrip("/")
    admin_dsn = url._replace(path="/postgres").geturl()
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (dbname,)).fetchone():
            conn.execute(f'CREATE DATABASE "{dbname}"')


@pytest.fixture(scope="session", autouse=True)
def _database():
    if os.environ.get("E2E"):          # e2e tests talk to the docker stack, not to a local DB
        yield
        return
    _create_test_database()
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(autouse=True)
def _clean_tables(_database):
    if os.environ.get("E2E"):
        yield
        return
    with engine.begin() as conn:
        conn.execute(text(
            "TRUNCATE idempotency_keys, booking_events, bookings, resource_files, "
            "resources, buildings, users RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def storage():
    fake = FakeStorage()
    app.dependency_overrides[get_storage] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_storage, None)


@pytest.fixture
def redis_client():
    return fakeredis.FakeRedis(decode_responses=True)


@pytest.fixture
def client(storage, redis_client):
    cache = Cache(redis_client)
    app.dependency_overrides[get_cache] = lambda: cache
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.pop(get_cache, None)


# ---------- data helpers ----------
def make_user(email: str, role: str = "user", password: str = "Passw0rd123") -> User:
    with SessionLocal() as db:
        user = User(email=email, full_name=email.split("@")[0].title(),
                    password_hash=hash_password(password), role=role)
        db.add(user)
        db.commit()
        return user


def login(client: TestClient, email: str, password: str = "Passw0rd123") -> dict:
    r = client.post("/api/v1/auth/login", data={"username": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def make_resource(name="Room 1", *, requires_approval=False, capacity=10, type_="room",
                  building="Main") -> Resource:
    with SessionLocal() as db:
        b = db.query(Building).filter_by(name=building).first() or Building(name=building)
        db.add(b)
        db.flush()
        r = Resource(building_id=b.id, name=name, type=type_, capacity=capacity,
                     requires_approval=requires_approval)
        db.add(r)
        db.commit()
        return db.get(Resource, r.id)


def slot(hours_ahead: float = 48, minutes: int = 60) -> dict:
    """A bookable window far enough ahead to satisfy the cancellation-notice rule."""
    start = (datetime.now(timezone.utc) + timedelta(hours=hours_ahead)).replace(second=0, microsecond=0)
    return {"start_time": start.isoformat(), "end_time": (start + timedelta(minutes=minutes)).isoformat()}


def book(client, headers, resource, window=None, key=None, **extra):
    body = {"resource_id": str(resource.id), **(window or slot()), **extra}
    return client.post("/api/v1/bookings", json=body, headers={**headers, "Idempotency-Key": key or str(uuid.uuid4())})


@pytest.fixture
def admin_h(client):
    make_user("admin@test.kz", "admin")
    return login(client, "admin@test.kz")


@pytest.fixture
def alice_h(client):
    make_user("alice@test.kz")
    return login(client, "alice@test.kz")


@pytest.fixture
def bob_h(client):
    make_user("bob@test.kz")
    return login(client, "bob@test.kz")


@pytest.fixture
def room():
    return make_resource("Room 1")
