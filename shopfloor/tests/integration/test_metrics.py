import httpx
import pytest

from .conftest import WORKER_METRICS_URLS

pytestmark = pytest.mark.integration

API_METRICS = [
    "http_requests_total",
    "http_request_duration_seconds_bucket",
    "product_cache_items",
    "db_pool_size",
    "db_pool_connections_in_use",
    "db_pool_requests_waiting",
    "db_pool_timeouts_total",
    "orders_created_total",
    "orders_enqueue_failed_total",
]

WORKER_METRICS = [
    "orders_processed_total",
    "orders_failed_total",
    "orders_redelivered_total",
    "orders_dead_lettered_total",
    "order_processing_duration_seconds_bucket",
    "queue_lag",
    "queue_pending",
    "queue_oldest_pending_seconds",
    "queue_dlq_length",
    "orders_pending_oldest_seconds",
    "db_pool_size",
    "db_pool_connections_in_use",
]


def _names(text: str) -> set[str]:
    return {
        line.split("{")[0].split(" ")[0]
        for line in text.splitlines()
        if line and not line.startswith("#")
    }


def test_api_metrics_exposed(api):
    api.get("/products")
    names = _names(api.get("/metrics").text)
    missing = [m for m in API_METRICS if m not in names]
    assert not missing


@pytest.mark.parametrize("url", WORKER_METRICS_URLS)
def test_worker_metrics_exposed(url):
    response = httpx.get(f"{url}/metrics", timeout=5)
    assert response.status_code == 200
    names = _names(response.text)
    missing = [m for m in WORKER_METRICS if m not in names]
    assert not missing
    assert httpx.get(f"{url}/healthz", timeout=5).json() == {"status": "ok"}
