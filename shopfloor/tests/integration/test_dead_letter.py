import pytest

from .conftest import MAX_DELIVERIES, RECLAIM_IDLE_MS, wait_for

pytestmark = pytest.mark.integration


def test_malformed_entry_dead_lettered(rds):
    entry_id = rds.xadd("orders", {"junk": "not-an-order"})

    def in_dlq():
        matches = [f for _id, f in rds.xrange("orders.dlq") if f.get("source_id") == entry_id]
        return matches[0] if matches else None

    # Delivered MAX_DELIVERIES times, each retry after RECLAIM_IDLE_MS (+5 s reclaim tick).
    timeout = (MAX_DELIVERIES + 1) * (RECLAIM_IDLE_MS / 1000 + 5) + 15
    dead = wait_for(in_dlq, timeout=timeout, interval=1, what="entry to reach orders.dlq")
    assert dead["junk"] == "not-an-order"
    assert dead["reason"] == "max_deliveries_exceeded"
    assert int(dead["deliveries"]) == MAX_DELIVERIES
    # The original is acknowledged, so it no longer counts as pending.
    assert not rds.xpending_range("orders", "fulfilment", entry_id, entry_id, 1)
