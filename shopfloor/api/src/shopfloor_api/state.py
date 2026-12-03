"""Process-wide resources shared by request handlers."""

from dataclasses import dataclass
from typing import Any

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis
from starlette.requests import Request

from shopfloor_api.cache import TTLCache
from shopfloor_api.models import Product
from shopfloor_api.settings import ApiSettings

# A cached product read: the full active list, one product, or None (a cached miss).
CachedProducts = tuple[Product, ...] | Product | None


@dataclass(frozen=True)
class AppState:
    settings: ApiSettings
    pool: AsyncConnectionPool[AsyncConnection[Any]]
    redis: "Redis"
    product_cache: TTLCache[CachedProducts]


def get_state(request: Request) -> AppState:
    state: AppState = request.app.state.shopfloor
    return state
