"""SQL used by the worker. Every transition is guarded so redelivery is safe (ADR-0002)."""

from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

Pool = AsyncConnectionPool[AsyncConnection[Any]]


class PostgresOrderStore:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def mark_processing(self, order_id: UUID) -> int | None:
        """Move to processing and count the attempt. None if the order is not
        pending/processing (already finished, or missing)."""
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE orders SET status = 'processing', attempts = attempts + 1,"
                " updated_at = now()"
                " WHERE id = %s AND status IN ('pending', 'processing')"
                " RETURNING attempts",
                (order_id,),
            )
            row = await cur.fetchone()
        return int(row[0]) if row else None

    async def get_status(self, order_id: UUID) -> str | None:
        async with self._pool.connection() as conn:
            cur = await conn.execute("SELECT status FROM orders WHERE id = %s", (order_id,))
            row = await cur.fetchone()
        return str(row[0]) if row else None

    async def mark_done(self, order_id: UUID) -> bool:
        """Complete the order. Returns False if it was already finished (a duplicate).

        The transaction is committed when the ``connection()`` block exits, i.e.
        before this method returns, so callers may ack after it returns.
        """
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE orders SET status = 'done', updated_at = now()"
                " WHERE id = %s AND status IN ('pending', 'processing')",
                (order_id,),
            )
            changed = cur.rowcount == 1
        return changed

    async def mark_failed(self, order_id: UUID) -> bool:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE orders SET status = 'failed', updated_at = now()"
                " WHERE id = %s AND status IN ('pending', 'processing')",
                (order_id,),
            )
            changed = cur.rowcount == 1
        return changed

    async def oldest_pending_seconds(self) -> float:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT COALESCE(EXTRACT(EPOCH FROM now() - min(created_at)), 0)"
                " FROM orders WHERE status = 'pending'"
            )
            row = await cur.fetchone()
        return float(row[0]) if row else 0.0
