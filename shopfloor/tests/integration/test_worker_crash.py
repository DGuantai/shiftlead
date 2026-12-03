"""ADR-0002: a worker killed mid-message loses nothing and completes nothing twice.

We start a real worker process on the host (same code as the container), with a
long WORK_TIME_MS so it is guaranteed to be mid-message, let it take some
entries from the shared group, SIGKILL it, and check that the Compose workers
reclaim and finish its orders exactly once.
"""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from .conftest import (
    PG_DSN,
    RECLAIM_IDLE_MS,
    REDIS_DIRECT_URL,
    create_order,
    order_row,
    wait_for,
)

pytestmark = pytest.mark.integration


def _consumer_names(rds) -> set[str]:
    return {c["name"] for c in rds.xinfo_consumers("orders", "fulfilment")}


def test_killed_worker_loses_nothing(api, pg, rds, tmp_path: Path):
    env = {
        **os.environ,
        "DATABASE_URL": PG_DSN,
        "REDIS_URL": REDIS_DIRECT_URL,
        "WORK_TIME_MS": "10000",
        "WORKER_BATCH_SIZE": "5",
        "SERVICE_VERSION": "it-doomed",
        "ENVIRONMENT": "ci",
    }
    log_path = tmp_path / "doomed-worker.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "shopfloor_worker"], env=env, stdout=log, stderr=log
        )
    consumer = f"{socket.gethostname()}-{proc.pid}"
    try:
        wait_for(
            lambda: consumer in _consumer_names(rds) or proc.poll() is not None,
            timeout=20,
            what="doomed worker to join the group",
        )
        assert proc.poll() is None, log_path.read_text()

        created: list[str] = []

        def doomed_holds_entries():
            created.append(create_order(api))
            return rds.xpending_range("orders", "fulfilment", "-", "+", 50, consumer)

        held = wait_for(doomed_holds_entries, timeout=30, interval=0.05, what="doomed to hold")
        held_ids = [entry["message_id"] for entry in held]
        held_orders = [rds.xrange("orders", i, i)[0][1]["order_id"] for i in held_ids]
        # It has started on them: they are 'processing' in Postgres, not yet done.
        wait_for(
            lambda: all(order_row(pg, o)[0] == "processing" for o in held_orders),
            timeout=10,
            what="doomed worker to start processing",
        )
    finally:
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=10)

    timeout = RECLAIM_IDLE_MS / 1000 + 30
    wait_for(
        lambda: all(order_row(pg, o)[0] == "done" for o in created),
        timeout=timeout,
        interval=1,
        what="every order, including the killed worker's, to reach done",
    )
    first_seen = {o: order_row(pg, o) for o in created}
    for order_id in held_orders:
        status, attempts, _ = first_seen[order_id]
        assert status == "done"
        assert attempts >= 2, "the killed worker's attempt should have been counted"

    # Nothing is left pending on the dead consumer, nothing was dead-lettered.
    assert not rds.xpending_range("orders", "fulfilment", "-", "+", 50, consumer)
    dlq_sources = {f.get("source_id") for _id, f in rds.xrange("orders.dlq")}
    assert not dlq_sources & set(held_ids)

    # Completed exactly once: a second completion would bump updated_at.
    time.sleep(3)
    assert {o: order_row(pg, o) for o in created} == first_seen
