import fakeredis
import redis

from app.cache import Cache


class BrokenRedis:
    def __getattr__(self, name):
        def fail(*a, **k):
            raise redis.ConnectionError("down")
        return fail


def test_cache_roundtrip_and_invalidation():
    c = Cache(fakeredis.FakeRedis(decode_responses=True))
    assert c.get("ns", {"a": 1}) is None
    c.set("ns", {"a": 1}, {"v": 1})
    assert c.get("ns", {"a": 1}) == {"v": 1}
    c.invalidate_resources()
    assert c.get("ns", {"a": 1}) is None


def test_cache_degrades_silently_when_redis_down():
    c = Cache(BrokenRedis())
    assert c.get("ns", {}) is None
    c.set("ns", {}, {"v": 1})        # must not raise
    c.invalidate_resources()          # must not raise
    assert c.ping() is False


def test_cache_disabled_without_client():
    c = Cache(None)
    c.set("ns", {}, 1)
    assert c.get("ns", {}) is None
