"""Application factory."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from redis.asyncio import Redis
from redis.exceptions import RedisError

from shopfloor_api.cache import TTLCache
from shopfloor_api.metrics import PRODUCT_CACHE_ITEMS, RequestContextMiddleware
from shopfloor_api.pricing import UnknownProductsError
from shopfloor_api.routes import health, orders, products
from shopfloor_api.settings import ApiSettings
from shopfloor_api.state import AppState, CachedProducts
from shopfloor_common.db import DB_POOL_TIMEOUTS, POOL_STATS, create_pool
from shopfloor_common.logging import error_text, log_event
from shopfloor_common.redis_client import create_redis

logger = logging.getLogger("shopfloor.api")

PRODUCT_CACHE_TTL_SECONDS = 60.0


def create_app(
    settings: ApiSettings,
    *,
    pool: AsyncConnectionPool[AsyncConnection[Any]] | None = None,
    redis: "Redis | None" = None,
) -> FastAPI:
    """Build the app. Pass ``pool``/``redis`` to inject them (tests); otherwise they are
    created here and opened/closed with the app's lifespan."""
    owns_resources = pool is None
    state = AppState(
        settings=settings,
        pool=pool if pool is not None else create_pool(settings, "shopfloor-api"),
        redis=redis if redis is not None else create_redis(settings.redis_url),
        product_cache=TTLCache[CachedProducts](settings.cache_max_items, PRODUCT_CACHE_TTL_SECONDS),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if owns_resources:
            # Don't wait for connections: start serving and let /readyz report.
            await state.pool.open(wait=False)
        POOL_STATS.attach(state.pool)
        PRODUCT_CACHE_ITEMS.set_function(lambda: len(state.product_cache))
        log_event(
            logger,
            "service.started",
            "api started",
            environment=settings.environment,
            cache_max_items=settings.cache_max_items,
        )
        yield
        log_event(logger, "service.stopping", "api shutting down")
        POOL_STATS.attach(None)
        if owns_resources:
            await state.pool.close()
            await state.redis.aclose()

    app = FastAPI(title="Shopfloor API", version=settings.service_version, lifespan=lifespan)
    app.state.shopfloor = state
    app.add_middleware(RequestContextMiddleware)
    app.include_router(orders.router)
    app.include_router(products.router)
    app.include_router(health.router)
    _register_error_handlers(app)
    return app


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(UnknownProductsError)
    async def _unknown_products(_: Request, exc: UnknownProductsError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": str(exc), "unknown_skus": exc.skus},
        )

    @app.exception_handler(PoolTimeout)
    async def _pool_timeout(request: Request, exc: PoolTimeout) -> JSONResponse:
        DB_POOL_TIMEOUTS.inc()
        log_event(
            logger,
            "db.pool.timeout",
            "timed out waiting for a database connection",
            level=logging.WARNING,
            error=error_text(exc),
            path=request.url.path,
        )
        return JSONResponse(status_code=503, content={"detail": "database busy, retry later"})

    @app.exception_handler(psycopg.OperationalError)
    async def _db_unavailable(request: Request, exc: psycopg.OperationalError) -> JSONResponse:
        log_event(
            logger,
            "dependency.unreachable",
            "database error while serving request",
            level=logging.ERROR,
            dependency="postgres",
            error=error_text(exc),
            path=request.url.path,
        )
        return JSONResponse(status_code=503, content={"detail": "database unavailable"})

    @app.exception_handler(RedisError)
    async def _redis_unavailable(request: Request, exc: RedisError) -> JSONResponse:
        log_event(
            logger,
            "dependency.unreachable",
            "redis error while serving request",
            level=logging.ERROR,
            dependency="redis",
            error=error_text(exc),
            path=request.url.path,
        )
        return JSONResponse(status_code=503, content={"detail": "queue unavailable"})
