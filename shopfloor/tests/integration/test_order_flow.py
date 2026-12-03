import asyncio
import uuid

import pytest
from psycopg_pool import AsyncConnectionPool

from shopfloor_worker.repository import PostgresOrderStore

from .conftest import PG_DSN, create_order, order_row, wait_for

pytestmark = pytest.mark.integration


def test_order_reaches_done(api, pg):
    order_id = create_order(api)
    assert api.get(f"/orders/{order_id}").json()["status"] in ("pending", "processing", "done")
    wait_for(
        lambda: api.get(f"/orders/{order_id}").json()["status"] == "done",
        timeout=15,
        what="order to reach done",
    )
    status, attempts, _ = order_row(pg, order_id)
    assert (status, attempts) == ("done", 1)


def test_order_listing_filters_by_status(api):
    order_id = create_order(api)
    wait_for(lambda: api.get(f"/orders/{order_id}").json()["status"] == "done", timeout=15)
    done = api.get("/orders", params={"status": "done", "limit": 200}).json()
    assert all(o["status"] == "done" for o in done)
    assert order_id in {o["id"] for o in done}


def test_stream_entry_carries_traceparent(api, rds):
    traceparent = f"00-{uuid.uuid4().hex}-{uuid.uuid4().hex[:16]}-01"
    order_id = create_order(api, headers={"traceparent": traceparent})
    entries = rds.xrevrange("orders", count=500)
    [fields] = [f for _id, f in entries if f.get("order_id") == order_id]
    assert fields["traceparent"] == traceparent
    assert fields["enqueued_at"].isdigit()


def test_mark_done_is_idempotent(pg):
    order_id = uuid.uuid4()
    pg.execute(
        "INSERT INTO orders (id, customer_id, items, total_cents) VALUES (%s, 'it', '[]', 0)",
        (order_id,),
    )

    async def scenario() -> tuple[int | None, bool, bool, int | None]:
        async with AsyncConnectionPool(PG_DSN, min_size=1, max_size=2) as pool:
            store = PostgresOrderStore(pool)
            attempts = await store.mark_processing(order_id)
            first = await store.mark_done(order_id)
            second = await store.mark_done(order_id)
            after = await store.mark_processing(order_id)
            return attempts, first, second, after

    attempts, first, second, after = asyncio.run(scenario())
    assert (attempts, first, second, after) == (1, True, False, None)
    assert order_row(pg, str(order_id))[:2] == ("done", 1)


def test_duplicate_entry_for_finished_order_is_acked_without_work(api, pg, rds):
    order_id = create_order(api)
    wait_for(lambda: order_row(pg, order_id)[0] == "done", timeout=15)
    _, attempts, updated_at = order_row(pg, order_id)

    entry_id = rds.xadd("orders", {"order_id": order_id, "enqueued_at": "0"})
    wait_for(
        lambda: (
            not rds.xpending_range("orders", "fulfilment", entry_id, entry_id, 1)
            and _was_delivered(rds, entry_id)
        ),
        timeout=15,
        what="duplicate entry to be acked",
    )
    assert order_row(pg, order_id) == ("done", attempts, updated_at)


def _was_delivered(rds, entry_id: str) -> bool:
    [group] = [g for g in rds.xinfo_groups("orders") if g["name"] == "fulfilment"]
    last = group["last-delivered-id"]
    return tuple(map(int, last.split("-"))) >= tuple(map(int, entry_id.split("-")))
