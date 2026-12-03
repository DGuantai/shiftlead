"""Faults injected through Toxiproxy (ADR-0005)."""

import time
from typing import Any

import pytest

from .conftest import create_order, wait_for

pytestmark = pytest.mark.integration


def _ready(api) -> tuple[int, dict[str, Any]]:
    response = api.get("/readyz")
    return response.status_code, response.json()


def test_readyz_fails_when_postgres_cut(api, toxiproxy):
    assert _ready(api)[0] == 200

    toxiproxy.post("/proxies/postgres", json={"enabled": False}).raise_for_status()
    wait_for(lambda: _ready(api)[0] == 503, timeout=5, what="readiness to fail")
    _, body = _ready(api)
    assert body["checks"] == {"postgres": "fail", "redis": "ok"}
    # Liveness is unaffected: a dependency outage must not restart the api.
    assert api.get("/healthz").status_code == 200

    toxiproxy.post("/proxies/postgres", json={"enabled": True}).raise_for_status()
    wait_for(lambda: _ready(api)[0] == 200, timeout=15, what="readiness to recover")


def test_postgres_latency_raises_api_latency(api, toxiproxy):
    order_id = create_order(api)

    def timed_get() -> float:
        start = time.perf_counter()
        assert api.get(f"/orders/{order_id}").status_code == 200
        return time.perf_counter() - start

    baseline = min(timed_get() for _ in range(5))
    toxiproxy.post(
        "/proxies/postgres/toxics",
        json={"name": "slow", "type": "latency", "attributes": {"latency": 150}},
    ).raise_for_status()
    slowed = min(timed_get() for _ in range(3))
    assert slowed >= baseline + 0.15
    # Readiness is SELECT 1 plus its commit: ~300 ms, inside the 500 ms budget.
    assert _ready(api)[0] == 200

    toxiproxy.post(
        "/proxies/postgres/toxics/slow", json={"attributes": {"latency": 1000}}
    ).raise_for_status()
    assert _ready(api) == (
        503,
        {"status": "not_ready", "checks": {"postgres": "fail", "redis": "ok"}},
    )
