import random
import uuid

import pytest

from shopfloor_worker.entries import (
    MalformedEntryError,
    entry_id_ms,
    jittered_seconds,
    parse_entry,
    should_dead_letter,
)


@pytest.mark.parametrize(
    ("times_delivered", "max_deliveries", "expected"),
    [(1, 3, False), (2, 3, False), (3, 3, False), (4, 3, True), (10, 3, True), (2, 1, True)],
)
def test_should_dead_letter(times_delivered, max_deliveries, expected):
    assert should_dead_letter(times_delivered, max_deliveries) is expected


def test_parse_entry():
    order_id = uuid.uuid4()
    entry = parse_entry(
        {
            "order_id": str(order_id),
            "enqueued_at": "1733222400000",
            "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
        }
    )
    assert entry.order_id == order_id
    assert entry.enqueued_at_ms == 1733222400000
    assert entry.trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"


def test_parse_entry_without_optional_fields():
    entry = parse_entry({"order_id": str(uuid.uuid4())})
    assert entry.enqueued_at_ms is None
    assert entry.trace_id is None


@pytest.mark.parametrize("fields", [{}, {"order_id": ""}, {"order_id": "42"}, {"junk": "x"}])
def test_malformed_entries(fields):
    with pytest.raises(MalformedEntryError):
        parse_entry(fields)


def test_jitter_stays_within_twenty_percent():
    rng = random.Random(7)
    samples = [jittered_seconds(200, rng) for _ in range(2000)]
    assert min(samples) >= 0.16
    assert max(samples) <= 0.24
    assert jittered_seconds(0, rng) == 0


def test_entry_id_ms():
    assert entry_id_ms("1733222400000-7") == 1733222400000
