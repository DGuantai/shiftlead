"""Error mapping at the HTTP edge, with fake dependencies (no network)."""

import contextlib
import json
import logging

import pytest
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout

from shopfloor_api.app import create_app
from shopfloor_api.settings import ApiSettings
from shopfloor_common.logging import JsonFormatter


class ExhaustedPool:
    """Behaves like an AsyncConnectionPool with every connection checked out."""

    @contextlib.asynccontextmanager
    async def connection(self, timeout: float | None = None):  # noqa: ASYNC109 - pool API
        raise PoolTimeout("couldn't get a connection after 5.00 sec")
        yield  # pragma: no cover

    def get_stats(self) -> dict[str, int]:
        return {"pool_size": 10, "pool_available": 0, "pool_max": 10, "requests_waiting": 7}


class FakeRedis:
    async def ping(self) -> bool:
        return True


@pytest.fixture
def client():
    settings = ApiSettings(database_url="postgresql://x@y/z", redis_url="redis://r:6379/0")
    app = create_app(settings, pool=ExhaustedPool(), redis=FakeRedis())  # type: ignore[arg-type]
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_pool_timeout_maps_to_503(client, caplog):
    with caplog.at_level(logging.WARNING):
        response = client.get("/orders/1b7d2a8e-6a51-4a64-9f0b-6a3c1e1d0a11")
    assert response.status_code == 503
    events = [getattr(r, "event", None) for r in caplog.records]
    assert "db.pool.timeout" in events


def test_pool_metrics_reflect_exhaustion(client):
    body = client.get("/metrics").text
    assert "db_pool_connections_in_use 10.0" in body
    assert "db_pool_requests_waiting 7.0" in body


def test_readyz_reports_postgres_failure(client):
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"] == {"postgres": "fail", "redis": "ok"}


def test_healthz_does_not_touch_dependencies(client):
    assert client.get("/healthz").status_code == 200


def test_request_metrics_use_route_templates(client):
    client.get("/orders/1b7d2a8e-6a51-4a64-9f0b-6a3c1e1d0a11")
    body = client.get("/metrics").text
    assert 'route="/orders/{order_id}"' in body
    assert "1b7d2a8e" not in body


def test_validation_errors_are_422(client):
    response = client.post("/orders", json={"customer_id": "c", "items": []})
    assert response.status_code == 422


class BrokenPool(ExhaustedPool):
    @contextlib.asynccontextmanager
    async def connection(self, timeout: float | None = None):  # noqa: ASYNC109 - pool API
        raise RuntimeError("bug in a handler")
        yield  # pragma: no cover


def test_unhandled_errors_become_logged_500s(caplog):
    settings = ApiSettings(database_url="postgresql://x@y/z", redis_url="redis://r:6379/0")
    app = create_app(settings, pool=BrokenPool(), redis=FakeRedis())  # type: ignore[arg-type]
    with (
        TestClient(app, raise_server_exceptions=False) as test_client,
        caplog.at_level(logging.ERROR),
    ):
        response = test_client.get("/products")
        metrics = test_client.get("/metrics").text
    assert response.status_code == 500
    assert response.json() == {"detail": "internal server error"}
    [record] = [r for r in caplog.records if getattr(r, "event", None) == "http.unhandled_error"]
    line = json.loads(JsonFormatter("api", "t").format(record))
    assert line["error"] == "RuntimeError: bug in a handler"
    assert 'route="/products",status="500"' in metrics
