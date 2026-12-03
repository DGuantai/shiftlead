"""Pure helpers for stream entries: parsing, dead-letter decisions, timing."""

import random
from dataclasses import dataclass
from uuid import UUID

from shopfloor_common.tracecontext import parse_traceparent

JITTER = 0.2


class MalformedEntryError(ValueError):
    """The stream entry cannot be turned into an order to process."""


@dataclass(frozen=True)
class OrderEntry:
    order_id: UUID
    enqueued_at_ms: int | None
    traceparent: str | None

    @property
    def trace_id(self) -> str | None:
        return parse_traceparent(self.traceparent)


def parse_entry(fields: dict[str, str]) -> OrderEntry:
    raw_id = fields.get("order_id")
    if not raw_id:
        raise MalformedEntryError("entry has no order_id")
    try:
        order_id = UUID(raw_id)
    except ValueError as exc:
        raise MalformedEntryError(f"order_id is not a UUID: {raw_id[:64]!r}") from exc
    enqueued = fields.get("enqueued_at")
    return OrderEntry(
        order_id=order_id,
        enqueued_at_ms=int(enqueued) if enqueued and enqueued.isdigit() else None,
        traceparent=fields.get("traceparent") or None,
    )


def order_id_or_none(fields: dict[str, str]) -> UUID | None:
    try:
        return parse_entry(fields).order_id
    except MalformedEntryError:
        return None


def should_dead_letter(times_delivered: int, max_deliveries: int) -> bool:
    """True once an entry has been delivered ``max_deliveries`` times without an ack.

    ``times_delivered`` is the count *after* the current claim, so it includes the
    delivery we are about to make. With max_deliveries=3: deliveries 1, 2 and 3
    are processed; the 4th claim dead-letters.
    """
    return times_delivered > max_deliveries


def jittered_seconds(work_time_ms: int, rng: random.Random) -> float:
    """``work_time_ms`` +/-20%, in seconds."""
    factor = rng.uniform(1 - JITTER, 1 + JITTER)
    return max(work_time_ms * factor, 0.0) / 1000


def entry_id_ms(entry_id: str) -> int:
    """Milliseconds part of a stream ID such as ``1733222400000-0``."""
    return int(entry_id.split("-", 1)[0])
