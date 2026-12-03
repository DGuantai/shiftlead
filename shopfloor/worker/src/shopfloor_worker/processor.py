"""Processing of one stream entry. The ack discipline lives here (ADR-0002)."""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from shopfloor_common.logging import error_text, log_event, trace_id_var
from shopfloor_worker.entries import jittered_seconds, order_id_or_none, parse_entry
from shopfloor_worker.metrics import ORDERS_FAILED, ORDERS_PROCESSED, PROCESSING_DURATION

logger = logging.getLogger("shopfloor.worker")


class OrderStore(Protocol):
    async def mark_processing(self, order_id: UUID) -> int | None: ...
    async def get_status(self, order_id: UUID) -> str | None: ...
    async def mark_done(self, order_id: UUID) -> bool: ...


class Acker(Protocol):
    async def __call__(self, entry_id: str) -> None: ...


class Outcome(StrEnum):
    DONE = "done"
    DUPLICATE = "duplicate"
    FAILED = "failed"


class OrderNotFoundError(LookupError):
    pass


class Processor:
    def __init__(
        self,
        store: OrderStore,
        ack: Acker,
        work_time_ms: int,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._store = store
        self._ack = ack
        self._work_time_ms = work_time_ms
        self._sleep = sleep
        self._rng = rng or random.Random()

    async def process(self, entry_id: str, fields: dict[str, str]) -> Outcome:
        """Process one entry. Acks only after the outcome is committed; on any error
        the entry is left pending so it is reclaimed (and eventually dead-lettered)."""
        start = time.perf_counter()
        order_id = order_id_or_none(fields)
        token = trace_id_var.set(None)
        try:
            entry = parse_entry(fields)
            trace_id_var.set(entry.trace_id)
            attempts = await self._store.mark_processing(entry.order_id)
            if attempts is None:
                status = await self._store.get_status(entry.order_id)
                if status is None:
                    raise OrderNotFoundError(f"order {entry.order_id} does not exist")
                await self._ack(entry_id)
                log_event(
                    logger,
                    "order.duplicate_skipped",
                    f"order already {status}, acknowledging without work",
                    order_id=str(entry.order_id),
                    entry_id=entry_id,
                    status=status,
                )
                return Outcome.DUPLICATE

            await self._sleep(jittered_seconds(self._work_time_ms, self._rng))

            completed = await self._store.mark_done(entry.order_id)  # committed on return
            await self._ack(entry_id)
            duration = time.perf_counter() - start
            if not completed:
                log_event(
                    logger,
                    "order.duplicate_skipped",
                    "order completed by another consumer while we worked",
                    order_id=str(entry.order_id),
                    entry_id=entry_id,
                )
                return Outcome.DUPLICATE
            ORDERS_PROCESSED.inc()
            PROCESSING_DURATION.observe(duration)
            log_event(
                logger,
                "order.processed",
                "order fulfilled",
                order_id=str(entry.order_id),
                entry_id=entry_id,
                attempts=attempts,
                duration_ms=round(duration * 1000, 1),
            )
            return Outcome.DONE
        except Exception as exc:
            ORDERS_FAILED.inc()
            log_event(
                logger,
                "order.processing_failed",
                "processing failed; entry left pending for retry",
                level=logging.WARNING,
                order_id=str(order_id) if order_id else None,
                entry_id=entry_id,
                error=error_text(exc),
            )
            return Outcome.FAILED
        finally:
            trace_id_var.reset(token)
