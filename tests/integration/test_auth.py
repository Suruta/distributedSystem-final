from tests.conftest import login, make_user


def test_register_and_login_flow(client):
    r = client.post("/api/v1/auth/register",
                    json={"email": "New@Test.kz", "full_name": "New User", "password": "Passw0rd123"})
    assert r.status_code == 201
    assert r.json()["email"] == "new@test.kz" and r.json()["role"] == "user"
    assert "password" not in r.text
    headers = login(client, "new@test.kz")
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200 and me.json()["full_name"] == "New User"


def test_register_cannot_choose_admin_role(client):
    r = client.post("/api/v1/auth/register", json={
        "email": "x@test.kz", "full_name": "Xavier", "password": "Passw0rd123", "role": "admin"})
    assert r.status_code == 201 and r.json()["role"] == "user"


def test_duplicate_email_conflict(client):
    body = {"email": "dup@test.kz", "full_name": "Dup", "password": "Passw0rd123"}
    assert client.post("/api/v1/auth/register", json=body).status_code == 201
    r = client.post("/api/v1/auth/register", json=body)
    assert r.status_code == 409 and r.json()["code"] == "conflict"


def test_invalid_registration_input(client):
    r = client.post("/api/v1/auth/register", json={"email": "bad", "full_name": "A", "password": "weak"})
    assert r.status_code == 422 and r.json()["code"] == "validation_failed"


def test_wrong_password_rejected(client):
    make_user("u@test.kz")
    r = client.post("/api/v1/auth/login", data={"username": "u@test.kz", "password": "nope-nope1"})
    assert r.status_code == 401


def test_protected_endpoints_require_token(client):
    assert client.get("/api/v1/resources").status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401
