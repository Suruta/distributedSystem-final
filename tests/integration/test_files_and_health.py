from sqlalchemy import text

from app.database import engine
from tests.conftest import make_resource

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def _upload(client, headers, resource, data=PNG, ctype="image/png", name="photo.png"):
    return client.post(f"/api/v1/resources/{resource.id}/files", headers=headers,
                       files={"file": (name, data, ctype)})


def _files_in_db():
    with engine.connect() as c:
        return c.execute(text("SELECT count(*) FROM resource_files")).scalar()


def test_admin_uploads_and_users_get_presigned_urls(client, admin_h, alice_h, storage):
    room = make_resource()
    assert _upload(client, alice_h, room).status_code == 403
    r = _upload(client, admin_h, room, name="my photo (1).png")
    assert r.status_code == 201 and r.json()["url"].startswith("http://s3.test/resources/")
    assert len(storage.objects) == 1 and _files_in_db() == 1
    listed = client.get(f"/api/v1/resources/{room.id}/files", headers=alice_h)
    assert listed.status_code == 200 and listed.json()[0]["filename"] == "my_photo__1_.png"


def test_upload_validation(client, admin_h, storage):
    room = make_resource()
    assert _upload(client, admin_h, room, b"MZ", "application/x-msdownload", "a.exe").status_code == 422
    assert _upload(client, admin_h, room, b"").status_code == 422
    assert _upload(client, admin_h, room, b"0" * (5 * 1024 * 1024 + 1)).status_code == 422
    assert not storage.objects


def test_storage_outage_returns_503_and_leaves_no_metadata(client, admin_h, storage):
    room = make_resource()
    storage.fail_put = True
    assert _upload(client, admin_h, room).status_code == 503
    assert _files_in_db() == 0


def test_health_endpoints(client):
    assert client.get("/health").json()["status"] == "ok"
    r = client.get("/health/ready")
    assert r.status_code == 200 and r.json()["dependencies"]["database"] is True
    assert client.get("/health").headers["x-served-by"]
