"""SQL used by the api. Explicit queries, no ORM (ADR-0003)."""

from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from shopfloor_api.models import Order, OrderItem, OrderStatus, Product

_ORDER_COLUMNS = "id, customer_id, items, total_cents, status, attempts, created_at, updated_at"


async def fetch_active_prices(conn: AsyncConnection[Any], skus: list[str]) -> dict[str, int]:
    cur = await conn.execute(
        "SELECT sku, price_cents FROM products WHERE active AND sku = ANY(%s)", (skus,)
    )
    return {sku: price for sku, price in await cur.fetchall()}


async def insert_order(
    conn: AsyncConnection[Any],
    order_id: UUID,
    customer_id: str,
    items: list[OrderItem],
    total_cents: int,
) -> None:
    await conn.execute(
        "INSERT INTO orders (id, customer_id, items, total_cents, status)"
        " VALUES (%s, %s, %s, %s, 'pending')",
        (order_id, customer_id, Jsonb([item.model_dump() for item in items]), total_cents),
    )


async def get_order(conn: AsyncConnection[Any], order_id: UUID) -> Order | None:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(f"SELECT {_ORDER_COLUMNS} FROM orders WHERE id = %s", (order_id,))
        row = await cur.fetchone()
    return Order.model_validate(row) if row else None


async def list_orders(
    conn: AsyncConnection[Any], status: OrderStatus | None, limit: int
) -> list[Order]:
    async with conn.cursor(row_factory=dict_row) as cur:
        if status is None:
            await cur.execute(
                f"SELECT {_ORDER_COLUMNS} FROM orders ORDER BY created_at DESC LIMIT %s",
                (limit,),
            )
        else:
            await cur.execute(
                f"SELECT {_ORDER_COLUMNS} FROM orders WHERE status = %s"
                " ORDER BY created_at DESC LIMIT %s",
                (status.value, limit),
            )
        rows = await cur.fetchall()
    return [Order.model_validate(row) for row in rows]


async def list_active_products(conn: AsyncConnection[Any]) -> list[Product]:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            "SELECT sku, name, price_cents, active FROM products WHERE active ORDER BY sku"
        )
        rows = await cur.fetchall()
    return [Product.model_validate(row) for row in rows]


async def get_product(conn: AsyncConnection[Any], sku: str) -> Product | None:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            "SELECT sku, name, price_cents, active FROM products WHERE sku = %s", (sku,)
        )
        row = await cur.fetchone()
    return Product.model_validate(row) if row else None
