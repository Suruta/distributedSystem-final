import pytest
from sqlalchemy import text

from app.config import Settings
from app.database import engine
from app.errors import ServiceUnavailable
from app import seed, storage as storage_module


def _count(table):
    with engine.connect() as c:
        return c.execute(text(f"SELECT count(*) FROM {table}")).scalar()


def test_seed_is_idempotent_and_creates_admin():
    seed.run()
    first = (_count("users"), _count("buildings"), _count("resources"))
    seed.run()
    assert (_count("users"), _count("buildings"), _count("resources")) == first
    with engine.connect() as c:
        assert c.execute(text("SELECT role FROM users WHERE email='admin@campus.kz'")).scalar() == "admin"
    assert first[2] >= 5


@pytest.fixture
def unreachable_s3(monkeypatch):
    s = Settings(s3_endpoint="http://127.0.0.1:1", s3_public_endpoint="http://localhost:9000")
    monkeypatch.setattr(storage_module, "get_settings", lambda: s)
    return storage_module.S3Storage()


def test_real_s3_client_maps_outage_to_503_error(unreachable_s3):
    with pytest.raises(ServiceUnavailable):
        unreachable_s3.put("k", b"data", "image/png")
    assert unreachable_s3.ping() is False
    unreachable_s3.delete("k")  # best-effort delete never raises


def test_presigned_url_uses_public_endpoint_and_expiry(unreachable_s3):
    url = unreachable_s3.presigned_url("resources/1/a.png")
    assert url.startswith("http://localhost:9000/campus-booking/resources/1/a.png?")
    assert "X-Amz-Expires=300" in url and "X-Amz-Signature=" in url
