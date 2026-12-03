"""Postgres connection pool and pool metrics (ADR-0003)."""

from collections.abc import Iterator

from prometheus_client import REGISTRY, Counter
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from psycopg_pool import AsyncConnectionPool

from shopfloor_common.config import DatabasePoolSettings

# How long a caller waits for a free connection before PoolTimeout. Kept short so
# an exhausted pool fails fast (503) instead of piling up requests.
POOL_CHECKOUT_TIMEOUT_SECONDS = 5.0

DB_POOL_TIMEOUTS = Counter(
    "db_pool_timeouts_total", "Requests that gave up waiting for a database connection"
)


def create_pool(settings: DatabasePoolSettings, name: str) -> AsyncConnectionPool:
    """Create (but do not open) the process-wide pool."""
    return AsyncConnectionPool(
        conninfo=settings.database_url,
        min_size=settings.db_pool_min,
        max_size=settings.db_pool_max,
        timeout=POOL_CHECKOUT_TIMEOUT_SECONDS,
        name=name,
        open=False,
        kwargs={"application_name": name, "connect_timeout": 5},
    )


class PoolStatsCollector(Collector):
    """Exports the current pool's state at scrape time."""

    def __init__(self) -> None:
        self._pool: AsyncConnectionPool | None = None

    def attach(self, pool: AsyncConnectionPool | None) -> None:
        self._pool = pool

    def collect(self) -> Iterator[GaugeMetricFamily]:
        stats = self._pool.get_stats() if self._pool is not None else {}
        size = stats.get("pool_size", 0)
        available = stats.get("pool_available", 0)
        yield GaugeMetricFamily(
            "db_pool_size", "Connections currently open in the pool", value=size
        )
        yield GaugeMetricFamily(
            "db_pool_max", "Configured maximum pool size", value=stats.get("pool_max", 0)
        )
        yield GaugeMetricFamily(
            "db_pool_connections_in_use",
            "Connections checked out of the pool",
            value=max(size - available, 0),
        )
        yield GaugeMetricFamily(
            "db_pool_requests_waiting",
            "Callers waiting for a connection",
            value=stats.get("requests_waiting", 0),
        )


POOL_STATS = PoolStatsCollector()
REGISTRY.register(POOL_STATS)
