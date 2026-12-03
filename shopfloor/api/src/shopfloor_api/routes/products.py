from fastapi import APIRouter, HTTPException, Request

from shopfloor_api import repository
from shopfloor_api.models import Product
from shopfloor_api.state import get_state

router = APIRouter(tags=["products"])

_ALL_ACTIVE = "__all_active__"


@router.get("/products")
async def list_products(request: Request) -> list[Product]:
    state = get_state(request)
    hit = state.product_cache.get(_ALL_ACTIVE)
    if hit is not None and isinstance(hit.value, tuple):
        return list(hit.value)
    async with state.pool.connection() as conn:
        products = await repository.list_active_products(conn)
    state.product_cache.set(_ALL_ACTIVE, tuple(products))
    return products


@router.get("/products/{sku}")
async def get_product(sku: str, request: Request) -> Product:
    state = get_state(request)
    key = f"sku:{sku}"
    hit = state.product_cache.get(key)
    if hit is not None:
        product = hit.value if isinstance(hit.value, Product) else None
    else:
        async with state.pool.connection() as conn:
            product = await repository.get_product(conn, sku)
        # Misses are cached too, so unknown SKUs don't hit the database every time.
        state.product_cache.set(key, product)
    if product is None:
        raise HTTPException(status_code=404, detail="product not found")
    return product
