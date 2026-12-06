from tests.conftest import FakeRedis


async def test_health_live_returns_alive(client):
    resp = await client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "alive"}
    assert "X-Correlation-ID" in resp.headers


async def test_health_ready_returns_ready_when_dependencies_ok(client):
    resp = await client.get("/health/ready")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ready",
        "checks": {"database": "ok", "redis": "ok"},
    }


async def test_health_ready_returns_503_when_redis_unavailable(client, fake_redis: FakeRedis):
    fake_redis.healthy = False
    resp = await client.get("/health/ready")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["redis"] == "unavailable"
