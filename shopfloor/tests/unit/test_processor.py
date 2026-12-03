"""The processor's ack discipline (ADR-0002): ack only after the commit, never on failure,
and redelivered work for a finished order is acked without being redone."""

import asyncio
import uuid
from typing import Any
from uuid import UUID

from shopfloor_worker.processor import Outcome, Processor


class FakeStore:
    """In-memory orders with the same guarded transitions as the SQL."""

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.orders: dict[UUID, dict[str, Any]] = {}
        self.fail_mark_done = False

    def add(self, status: str = "pending") -> UUID:
        order_id = uuid.uuid4()
        self.orders[order_id] = {"status": status, "attempts": 0}
        return order_id

    async def mark_processing(self, order_id: UUID) -> int | None:
        order = self.orders.get(order_id)
        if order is None or order["status"] not in ("pending", "processing"):
            return None
        order["status"] = "processing"
        order["attempts"] += 1
        return int(order["attempts"])

    async def get_status(self, order_id: UUID) -> str | None:
        order = self.orders.get(order_id)
        return str(order["status"]) if order else None

    async def mark_done(self, order_id: UUID) -> bool:
        if self.fail_mark_done:
            self.events.append("commit_failed")
            raise ConnectionError("connection lost during commit")
        order = self.orders[order_id]
        if order["status"] not in ("pending", "processing"):
            return False
        order["status"] = "done"
        self.events.append("commit")
        return True


def _make(store: FakeStore, events: list[str]) -> Processor:
    async def ack(entry_id: str) -> None:
        events.append(f"ack:{entry_id}")

    async def no_sleep(_: float) -> None:
        return None

    return Processor(store, ack, work_time_ms=200, sleep=no_sleep)


def _run(coro):
    return asyncio.run(coro)


def test_ack_happens_after_commit():
    events: list[str] = []
    store = FakeStore(events)
    order_id = store.add()
    outcome = _run(_make(store, events).process("1-0", {"order_id": str(order_id)}))
    assert outcome is Outcome.DONE
    assert events == ["commit", "ack:1-0"]
    assert store.orders[order_id] == {"status": "done", "attempts": 1}


def test_no_ack_when_commit_fails():
    events: list[str] = []
    store = FakeStore(events)
    store.fail_mark_done = True
    order_id = store.add()
    outcome = _run(_make(store, events).process("1-0", {"order_id": str(order_id)}))
    assert outcome is Outcome.FAILED
    assert events == ["commit_failed"]


def test_redelivery_of_finished_order_is_acked_without_work():
    events: list[str] = []
    store = FakeStore(events)
    order_id = store.add(status="done")
    outcome = _run(_make(store, events).process("2-0", {"order_id": str(order_id)}))
    assert outcome is Outcome.DUPLICATE
    assert events == ["ack:2-0"]
    assert store.orders[order_id]["attempts"] == 0


def test_redelivery_after_crash_before_ack_completes_once():
    """Crash between commit and ack: the redelivery must not complete the order again."""
    events: list[str] = []
    store = FakeStore(events)
    order_id = store.add()
    processor = _make(store, events)
    _run(processor.process("3-0", {"order_id": str(order_id)}))
    _run(processor.process("3-0", {"order_id": str(order_id)}))
    assert events.count("commit") == 1
    assert events.count("ack:3-0") == 2


def test_order_left_processing_by_dead_worker_is_retried():
    events: list[str] = []
    store = FakeStore(events)
    order_id = store.add(status="processing")
    store.orders[order_id]["attempts"] = 1
    outcome = _run(_make(store, events).process("4-0", {"order_id": str(order_id)}))
    assert outcome is Outcome.DONE
    assert store.orders[order_id] == {"status": "done", "attempts": 2}


def test_malformed_entry_is_left_pending():
    events: list[str] = []
    outcome = _run(_make(FakeStore(events), events).process("5-0", {"junk": "x"}))
    assert outcome is Outcome.FAILED
    assert events == []


def test_unknown_order_is_left_pending():
    events: list[str] = []
    outcome = _run(_make(FakeStore(events), events).process("6-0", {"order_id": str(uuid.uuid4())}))
    assert outcome is Outcome.FAILED
    assert events == []
