import logging
import time
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response
from redis.exceptions import RedisError
from redis.typing import EncodableT, FieldT

from shopfloor_api import repository
from shopfloor_api.metrics import ORDERS_CREATED, ORDERS_ENQUEUE_FAILED
from shopfloor_api.models import CreateOrderRequest, CreateOrderResponse, Order, OrderStatus
from shopfloor_api.pricing import price_order
from shopfloor_api.state import get_state
from shopfloor_common.logging import error_text, log_event
from shopfloor_common.streams import ORDERS_STREAM

logger = logging.getLogger("shopfloor.api")

router = APIRouter(tags=["orders"])


@router.post("/orders", status_code=202)
async def create_order(
    body: CreateOrderRequest, request: Request, response: Response
) -> CreateOrderResponse:
    state = get_state(request)
    order_id = uuid4()

    async with state.pool.connection() as conn:
        prices = await repository.fetch_active_prices(conn, [item.sku for item in body.items])
        items, total = price_order(body.items, prices)
        await repository.insert_order(conn, order_id, body.customer_id, items, total)
    # The insert is committed here. The XADD below is a second, separate write: if
    # it fails the order stays 'pending' with nothing to process it. Known and
    # accepted, see ADR-0002 "the dual write".
    ORDERS_CREATED.inc()
    log_event(
        logger,
        "order.created",
        "order stored",
        order_id=str(order_id),
        customer_id=body.customer_id,
        total_cents=total,
        lines=len(items),
    )

    fields: dict[FieldT, EncodableT] = {
        "order_id": str(order_id),
        "enqueued_at": str(int(time.time() * 1000)),
    }
    traceparent = request.headers.get("traceparent")
    if traceparent:
        fields["traceparent"] = traceparent
    try:
        entry_id = await state.redis.xadd(
            ORDERS_STREAM, fields, maxlen=state.settings.stream_maxlen, approximate=True
        )
    except RedisError as exc:
        ORDERS_ENQUEUE_FAILED.inc()
        log_event(
            logger,
            "order.enqueue_failed",
            "order stored but could not be queued",
            level=logging.ERROR,
            order_id=str(order_id),
            error=error_text(exc),
        )
        raise HTTPException(status_code=503, detail="order could not be queued") from exc

    log_event(logger, "order.enqueued", "order queued", order_id=str(order_id), entry_id=entry_id)
    response.headers["Location"] = f"/orders/{order_id}"
    return CreateOrderResponse(id=order_id, status=OrderStatus.PENDING)


@router.get("/orders/{order_id}")
async def get_order(order_id: UUID, request: Request) -> Order:
    state = get_state(request)
    async with state.pool.connection() as conn:
        order = await repository.get_order(conn, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")
    return order


@router.get("/orders")
async def list_orders(
    request: Request,
    status: OrderStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[Order]:
    state = get_state(request)
    async with state.pool.connection() as conn:
        return await repository.list_orders(conn, status, limit)
