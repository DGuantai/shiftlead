"""The consume / reclaim / dead-letter loop (ADR-0002)."""

import asyncio
import contextlib
import logging
import time
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError, ResponseError
from redis.typing import EncodableT, FieldT

from shopfloor_common.logging import error_text, log_event
from shopfloor_common.streams import DLQ_STREAM, FULFILMENT_GROUP, ORDERS_STREAM
from shopfloor_worker.entries import entry_id_ms, order_id_or_none, should_dead_letter
from shopfloor_worker.metrics import (
    ORDERS_DEAD_LETTERED,
    ORDERS_PENDING_OLDEST_SECONDS,
    ORDERS_REDELIVERED,
    QUEUE_DLQ_LENGTH,
    QUEUE_LAG,
    QUEUE_OLDEST_PENDING_SECONDS,
    QUEUE_PENDING,
)
from shopfloor_worker.processor import Processor
from shopfloor_worker.repository import PostgresOrderStore
from shopfloor_worker.settings import WorkerSettings

logger = logging.getLogger("shopfloor.worker")

READ_BLOCK_MS = 2000
RECLAIM_INTERVAL_SECONDS = 5.0
RECLAIM_MAX_PAGES = 10
QUEUE_METRICS_INTERVAL_SECONDS = 5.0
DB_METRICS_INTERVAL_SECONDS = 15.0

Entry = tuple[str, dict[str, str] | None]


class Consumer:
    def __init__(
        self,
        settings: WorkerSettings,
        redis: "Redis",
        store: PostgresOrderStore,
        name: str,
    ) -> None:
        self._settings = settings
        self._redis = redis
        self._store = store
        self.name = name
        self.processor = Processor(store, self.ack, settings.work_time_ms)

    async def ack(self, entry_id: str) -> None:
        await self._redis.xack(ORDERS_STREAM, FULFILMENT_GROUP, entry_id)

    async def ensure_group(self) -> None:
        try:
            # From ID 0, so entries written before the group existed are processed.
            await self._redis.xgroup_create(ORDERS_STREAM, FULFILMENT_GROUP, id="0", mkstream=True)
            log_event(logger, "queue.group_created", "created consumer group")
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def run(self, stop: asyncio.Event) -> None:
        """Consume until ``stop`` is set; the in-flight batch always finishes."""
        backoff = 0.5
        last_reclaim = 0.0
        group_ready = False
        while not stop.is_set():
            try:
                if not group_ready:
                    await self.ensure_group()
                    group_ready = True
                if time.monotonic() - last_reclaim >= RECLAIM_INTERVAL_SECONDS:
                    await self.reclaim()
                    last_reclaim = time.monotonic()
                await self.read_batch()
                backoff = 0.5
            except ResponseError as exc:
                if "NOGROUP" in str(exc):
                    group_ready = False
                    continue
                log_event(
                    logger,
                    "worker.loop_error",
                    "redis command failed",
                    level=logging.ERROR,
                    error=error_text(exc),
                )
                await _sleep_unless(stop, backoff)
            except (RedisError, OSError) as exc:
                log_event(
                    logger,
                    "dependency.unreachable",
                    "redis unreachable, retrying",
                    level=logging.ERROR,
                    dependency="redis",
                    error=error_text(exc),
                )
                await _sleep_unless(stop, backoff)
                backoff = min(backoff * 2, 5.0)

    async def read_batch(self) -> None:
        response: Any = await self._redis.xreadgroup(
            FULFILMENT_GROUP,
            self.name,
            {ORDERS_STREAM: ">"},
            count=self._settings.worker_batch_size,
            block=READ_BLOCK_MS,
        )
        entries: list[Entry] = [entry for _stream, batch in response or [] for entry in batch]
        await self._process_all(entries)

    async def _process_all(self, entries: list[Entry]) -> None:
        runnable = [(entry_id, fields) for entry_id, fields in entries if fields is not None]
        if runnable:
            await asyncio.gather(*(self.processor.process(i, f) for i, f in runnable))

    async def reclaim(self) -> None:
        """Claim entries idle longer than RECLAIM_IDLE_MS; dead-letter those that have
        been delivered MAX_DELIVERIES times; process the rest."""
        cursor = "0-0"
        for _ in range(RECLAIM_MAX_PAGES):
            response: Any = await self._redis.xautoclaim(
                ORDERS_STREAM,
                FULFILMENT_GROUP,
                self.name,
                min_idle_time=self._settings.reclaim_idle_ms,
                start_id=cursor,
                count=self._settings.worker_batch_size,
            )
            cursor = response[0]
            claimed: list[Entry] = response[1] or []
            deleted: list[str] = response[2] if len(response) > 2 else []
            for entry_id in deleted:
                # Trimmed by MAXLEN while still pending: the order will never be
                # processed from the stream (ADR-0002).
                log_event(
                    logger,
                    "queue.entry_trimmed",
                    "pending entry was trimmed from the stream before it was acked",
                    level=logging.ERROR,
                    entry_id=entry_id,
                )

            to_process: list[Entry] = []
            for entry_id, fields in claimed:
                if fields is None:
                    continue
                deliveries = await self._delivery_count(entry_id)
                order_id = order_id_or_none(fields)
                if should_dead_letter(deliveries, self._settings.max_deliveries):
                    await self.dead_letter(entry_id, fields, deliveries)
                    continue
                ORDERS_REDELIVERED.inc()
                log_event(
                    logger,
                    "order.redelivered",
                    "reclaimed an idle pending entry",
                    level=logging.WARNING,
                    order_id=str(order_id) if order_id else None,
                    entry_id=entry_id,
                    deliveries=deliveries,
                )
                to_process.append((entry_id, fields))
            await self._process_all(to_process)
            if cursor == "0-0":
                break

    async def _delivery_count(self, entry_id: str) -> int:
        rows: Any = await self._redis.xpending_range(
            ORDERS_STREAM, FULFILMENT_GROUP, min=entry_id, max=entry_id, count=1
        )
        return int(rows[0]["times_delivered"]) if rows else 1

    async def dead_letter(self, entry_id: str, fields: dict[str, str], deliveries: int) -> None:
        """mark failed -> XADD orders.dlq -> XACK. Each step is idempotent or retried
        on the next reclaim, so a crash part-way through at worst duplicates a DLQ entry."""
        order_id = order_id_or_none(fields)
        # ``deliveries`` counts the claim we just made; that one is not attempted.
        attempted = deliveries - 1
        try:
            if order_id is not None:
                await self._store.mark_failed(order_id)
            dlq_fields: dict[FieldT, EncodableT] = {}
            dlq_fields.update(fields)
            dlq_fields["source_id"] = entry_id
            dlq_fields["deliveries"] = str(attempted)
            dlq_fields["reason"] = "max_deliveries_exceeded"
            dlq_fields["dead_lettered_at"] = str(int(time.time() * 1000))
            await self._redis.xadd(
                DLQ_STREAM, dlq_fields, maxlen=self._settings.stream_maxlen, approximate=True
            )
            await self.ack(entry_id)
        except Exception as exc:
            log_event(
                logger,
                "order.dead_letter_failed",
                "could not dead-letter entry; will retry on next reclaim",
                level=logging.ERROR,
                order_id=str(order_id) if order_id else None,
                entry_id=entry_id,
                error=error_text(exc),
            )
            return
        ORDERS_DEAD_LETTERED.inc()
        log_event(
            logger,
            "order.dead_lettered",
            f"moved to {DLQ_STREAM} after {attempted} deliveries",
            level=logging.ERROR,
            order_id=str(order_id) if order_id else None,
            entry_id=entry_id,
            deliveries=attempted,
        )

    async def leave_group_if_idle(self) -> None:
        """On shutdown, remove our consumer if it holds nothing, to keep XINFO tidy."""
        consumers: Any = await self._redis.xinfo_consumers(ORDERS_STREAM, FULFILMENT_GROUP)
        for consumer in consumers:
            if consumer["name"] == self.name and int(consumer["pending"]) == 0:
                await self._redis.xgroup_delconsumer(ORDERS_STREAM, FULFILMENT_GROUP, self.name)

    async def refresh_metrics(self, stop: asyncio.Event) -> None:
        """Refresh queue gauges every 5 s and the Postgres gauge every 15 s."""
        last_db = 0.0
        while not stop.is_set():
            try:
                await self._refresh_queue_metrics()
                if time.monotonic() - last_db >= DB_METRICS_INTERVAL_SECONDS:
                    last_db = time.monotonic()
                    ORDERS_PENDING_OLDEST_SECONDS.set(await self._store.oldest_pending_seconds())
            except Exception as exc:
                log_event(
                    logger,
                    "metrics.refresh_failed",
                    "could not refresh queue metrics",
                    level=logging.WARNING,
                    error=error_text(exc),
                )
            await _sleep_unless(stop, QUEUE_METRICS_INTERVAL_SECONDS)

    async def _refresh_queue_metrics(self) -> None:
        QUEUE_DLQ_LENGTH.set(await self._redis.xlen(DLQ_STREAM))
        if not await self._redis.exists(ORDERS_STREAM):
            # Before the first order, or after a reset: nothing queued.
            for gauge in (QUEUE_LAG, QUEUE_PENDING, QUEUE_OLDEST_PENDING_SECONDS):
                gauge.set(0)
            return
        groups: Any = await self._redis.xinfo_groups(ORDERS_STREAM)
        for group in groups:
            if group["name"] == FULFILMENT_GROUP:
                if group.get("lag") is not None:
                    QUEUE_LAG.set(int(group["lag"]))
                QUEUE_PENDING.set(int(group["pending"]))
        summary: Any = await self._redis.xpending(ORDERS_STREAM, FULFILMENT_GROUP)
        oldest = summary.get("min") if summary else None
        if oldest:
            age = time.time() - entry_id_ms(str(oldest)) / 1000
            QUEUE_OLDEST_PENDING_SECONDS.set(max(age, 0.0))
        else:
            QUEUE_OLDEST_PENDING_SECONDS.set(0)


async def _sleep_unless(stop: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), timeout=seconds)
