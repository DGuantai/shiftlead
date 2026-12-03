"""Entrypoint: ``python -m shopfloor_worker``."""

import asyncio
import contextlib
import logging
import os
import signal
import socket

from shopfloor_common.config import load_settings
from shopfloor_common.db import POOL_STATS, create_pool
from shopfloor_common.logging import configure_logging, error_text, log_event
from shopfloor_common.redis_client import create_redis
from shopfloor_worker.consumer import Consumer
from shopfloor_worker.http import start_metrics_server
from shopfloor_worker.repository import PostgresOrderStore
from shopfloor_worker.settings import WorkerSettings

logger = logging.getLogger("shopfloor.worker")


async def run(settings: WorkerSettings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    pool = create_pool(settings, "shopfloor-worker")
    await pool.open(wait=False)
    POOL_STATS.attach(pool)
    redis = create_redis(settings.redis_url)
    # hostname-pid: no two live processes share a consumer name. A restarted
    # container reuses its name, which is harmless: we only read '>' (new
    # entries), so old pending entries are reclaimed by XAUTOCLAIM (ADR-0002).
    consumer = Consumer(
        settings, redis, PostgresOrderStore(pool), f"{socket.gethostname()}-{os.getpid()}"
    )
    server = await start_metrics_server()
    log_event(
        logger,
        "service.started",
        "worker started",
        consumer=consumer.name,
        environment=settings.environment,
        batch_size=settings.worker_batch_size,
        reclaim_idle_ms=settings.reclaim_idle_ms,
        max_deliveries=settings.max_deliveries,
    )

    metrics_task = asyncio.create_task(consumer.refresh_metrics(stop))
    try:
        await consumer.run(stop)
    finally:
        log_event(logger, "service.stopping", "worker stopping", consumer=consumer.name)
        stop.set()
        metrics_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await metrics_task
        try:
            await consumer.leave_group_if_idle()
        except Exception as exc:
            log_event(
                logger,
                "worker.leave_group_failed",
                "could not remove consumer from group",
                level=logging.WARNING,
                error=error_text(exc),
            )
        server.close()
        await server.wait_closed()
        POOL_STATS.attach(None)
        await pool.close()
        await redis.aclose()
        log_event(logger, "service.stopped", "worker stopped", consumer=consumer.name)


def main() -> None:
    configure_logging("worker", os.environ.get("SERVICE_VERSION", "unknown"))
    settings = load_settings(WorkerSettings)
    configure_logging("worker", settings.service_version, settings.log_level)
    asyncio.run(run(settings))


if __name__ == "__main__":
    main()
