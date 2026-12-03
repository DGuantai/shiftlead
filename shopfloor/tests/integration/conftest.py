"""Integration tests run against the Compose stack (``make up``).

The harness talks to Postgres and Redis on their *direct* published ports, never
through Toxiproxy, so a fault injected under test cannot break setup or
assertions (ADR-0005). Override endpoints with SHOPFLOOR_* env vars.
"""

import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import redis

pytestmark = pytest.mark.integration

_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def _dotenv(name: str, default: str) -> str:
    if name in os.environ:
        return os.environ[name]
    if _ENV_FILE.exists():
        for line in _ENV_FILE.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                return value.strip()
    return default


PASSWORD = _dotenv("POSTGRES_PASSWORD", "shopfloor-local-only")
API_URL = os.environ.get("SHOPFLOOR_API_URL", "http://localhost:8000")
TOXIPROXY_URL = os.environ.get("SHOPFLOOR_TOXIPROXY_URL", "http://localhost:8474")
PG_DSN = os.environ.get(
    "SHOPFLOOR_PG_DSN", f"postgresql://shopfloor:{PASSWORD}@localhost:55432/shopfloor"
)
REDIS_DIRECT_URL = os.environ.get("SHOPFLOOR_REDIS_URL", "redis://localhost:56379/0")
WORKER_METRICS_URLS = os.environ.get(
    "SHOPFLOOR_WORKER_METRICS_URLS", "http://localhost:9101,http://localhost:9102"
).split(",")
RECLAIM_IDLE_MS = int(_dotenv("RECLAIM_IDLE_MS", "15000"))
MAX_DELIVERIES = int(_dotenv("MAX_DELIVERIES", "3"))


def wait_for[T](
    probe: Callable[[], T | None], timeout: float, interval: float = 0.25, what: str = ""
) -> T:
    """Poll ``probe`` until it returns something truthy, or fail after ``timeout``."""
    deadline = time.monotonic() + timeout
    last: T | None = None
    while time.monotonic() < deadline:
        last = probe()
        if last:
            return last
        time.sleep(interval)
    pytest.fail(f"timed out after {timeout:.0f}s waiting for {what or probe}; last={last!r}")


@pytest.fixture(scope="session", autouse=True)
def stack_is_up() -> None:
    try:
        response = httpx.get(f"{API_URL}/readyz", timeout=3)
    except httpx.HTTPError as exc:
        pytest.fail(f"Shopfloor stack not reachable at {API_URL} ({exc}). Run `make up` first.")
    if response.status_code != 200:
        pytest.fail(f"stack not ready: {response.text}")


@pytest.fixture(scope="session")
def api() -> Iterator[httpx.Client]:
    with httpx.Client(base_url=API_URL, timeout=10) as client:
        yield client


@pytest.fixture(scope="session")
def pg() -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        yield conn


@pytest.fixture(scope="session")
def rds() -> Iterator["redis.Redis"]:
    client = redis.Redis.from_url(REDIS_DIRECT_URL, decode_responses=True)
    yield client
    client.close()


@pytest.fixture
def toxiproxy() -> Iterator[httpx.Client]:
    """Toxiproxy API client. Every proxy is reset (enabled, no toxics) afterwards."""
    with httpx.Client(base_url=TOXIPROXY_URL, timeout=5) as client:
        client.post("/reset").raise_for_status()
        yield client
        client.post("/reset").raise_for_status()


def create_order(api: httpx.Client, headers: dict[str, str] | None = None) -> str:
    response = api.post(
        "/orders",
        json={"customer_id": "it-test", "items": [{"sku": "FST-M8-40", "quantity": 1}]},
        headers=headers or {},
    )
    assert response.status_code == 202, response.text
    order_id: str = response.json()["id"]
    return order_id


def order_row(pg: psycopg.Connection[Any], order_id: str) -> tuple[str, int, Any]:
    """(status, attempts, updated_at) for an order that must exist."""
    row = pg.execute(
        "SELECT status, attempts, updated_at FROM orders WHERE id = %s", (order_id,)
    ).fetchone()
    assert row is not None, f"order {order_id} not found"
    return (row[0], row[1], row[2])
