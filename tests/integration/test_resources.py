import uuid

from tests.conftest import book, make_resource, slot


def _payload(building_id, name="Lab X", **kw):
    return {"building_id": building_id, "name": name, "type": "lab", "capacity": 25, **kw}


def _building(client, admin_h, name="B1"):
    r = client.post("/api/v1/buildings", json={"name": name, "address": "Somewhere"}, headers=admin_h)
    assert r.status_code == 201
    return r.json()["id"]


def test_admin_creates_resource_user_cannot(client, admin_h, alice_h):
    bid = _building(client, admin_h)
    assert client.post("/api/v1/resources", json=_payload(bid), headers=alice_h).status_code == 403
    r = client.post("/api/v1/resources", json=_payload(bid), headers=admin_h)
    assert r.status_code == 201 and r.json()["building"]["name"] == "B1"


def test_create_resource_validation(client, admin_h):
    bid = _building(client, admin_h)
    for bad in ({"capacity": 0}, {"type": "spaceship"}, {"name": "x"}):
        r = client.post("/api/v1/resources", json=_payload(bid) | bad, headers=admin_h)
        assert r.status_code == 422, bad
    r = client.post("/api/v1/resources", json=_payload(99999), headers=admin_h)
    assert r.status_code == 422


def test_duplicate_resource_name_in_building_conflicts(client, admin_h):
    bid = _building(client, admin_h)
    assert client.post("/api/v1/resources", json=_payload(bid), headers=admin_h).status_code == 201
    assert client.post("/api/v1/resources", json=_payload(bid), headers=admin_h).status_code == 409


def test_filtered_listing_and_pagination(client, alice_h):
    make_resource("Alpha Room", capacity=10, type_="room")
    make_resource("Beta Lab", capacity=40, type_="lab")
    make_resource("Gamma Lab", capacity=20, type_="lab", building="Other")

    def names(**params):
        r = client.get("/api/v1/resources", params=params, headers=alice_h)
        assert r.status_code == 200
        return [i["name"] for i in r.json()["items"]], r.json()["total"]

    assert names()[1] == 3
    assert names(type="lab")[0] == ["Beta Lab", "Gamma Lab"]
    assert names(min_capacity=30)[0] == ["Beta Lab"]
    assert names(q="alpha")[0] == ["Alpha Room"]
    assert names(q="%")[0] == []                      # wildcard characters are not injectable
    assert names(limit=1, offset=1) == (["Beta Lab"], 3)
    assert client.get("/api/v1/resources", params={"limit": 1000}, headers=alice_h).status_code == 422


def test_availability_filter_excludes_busy_resources(client, alice_h):
    busy = make_resource("Busy")
    make_resource("Free")
    w = slot(72)
    assert book(client, alice_h, busy, w).status_code == 201
    r = client.get("/api/v1/resources", headers=alice_h,
                   params={"available_from": w["start_time"], "available_to": w["end_time"]})
    assert [i["name"] for i in r.json()["items"]] == ["Free"]
    assert client.get("/api/v1/resources", headers=alice_h,
                      params={"available_from": w["start_time"]}).status_code == 422


def test_availability_endpoint_lists_busy_slots(client, alice_h):
    room = make_resource()
    w = slot(72)
    book(client, alice_h, room, w)
    day = w["start_time"][:10]
    r = client.get(f"/api/v1/resources/{room.id}/availability", params={"day": day}, headers=alice_h)
    assert r.status_code == 200 and len(r.json()) == 1 and r.json()[0]["status"] == "confirmed"
    assert "user_id" not in r.json()[0]               # no personal data leaked
    assert client.get(f"/api/v1/resources/{uuid.uuid4()}/availability", params={"day": day},
                      headers=alice_h).status_code == 404


def test_update_deactivate_and_cache_invalidation(client, admin_h, alice_h, redis_client):
    room = make_resource("Cached Room")
    url = f"/api/v1/resources/{room.id}"
    assert client.get(url, headers=alice_h).json()["capacity"] == 10
    assert client.get(url, headers=alice_h).json()["capacity"] == 10      # served from cache
    assert any(k.startswith("resource:") for k in redis_client.keys("*"))

    assert client.patch(url, json={"capacity": 99}, headers=alice_h).status_code == 403
    assert client.patch(url, json={"capacity": 99}, headers=admin_h).status_code == 200
    assert client.get(url, headers=alice_h).json()["capacity"] == 99       # cache invalidated

    assert client.delete(url, headers=admin_h).status_code == 204
    listing = client.get("/api/v1/resources", headers=alice_h).json()
    assert listing["total"] == 0
    assert client.get("/api/v1/resources", params={"include_inactive": True}, headers=alice_h).json()["total"] == 1
    assert book(client, alice_h, room).status_code == 404                  # cannot book inactive


def test_unknown_resource_404(client, alice_h):
    assert client.get(f"/api/v1/resources/{uuid.uuid4()}", headers=alice_h).status_code == 404
