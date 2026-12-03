import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest

from shopfloor_api.state import AppState, get_state
from shopfloor_common.logging import error_text, log_event

logger = logging.getLogger("shopfloor.api")

router = APIRouter(tags=["operations"])

READINESS_TIMEOUT_SECONDS = 0.5


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up and serving. Deliberately checks no dependencies."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request) -> JSONResponse:
    """Readiness: Postgres and Redis both answer within 500 ms."""
    state = get_state(request)
    results = await asyncio.gather(
        _timed(_check_postgres(state)),
        _timed(_check_redis(state)),
        return_exceptions=True,
    )
    checks: dict[str, str] = {}
    for name, result in zip(("postgres", "redis"), results, strict=True):
        if isinstance(result, BaseException):
            checks[name] = "fail"
            log_event(
                logger,
                "dependency.unreachable",
                f"{name} not reachable within {READINESS_TIMEOUT_SECONDS}s",
                level=logging.WARNING,
                dependency=name,
                error=error_text(result) if str(result) else type(result).__name__,
            )
        else:
            checks[name] = "ok"
    ready = all(v == "ok" for v in checks.values())
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"status": "ready" if ready else "not_ready", "checks": checks},
    )


async def _timed(check: Any) -> None:
    await asyncio.wait_for(check, timeout=READINESS_TIMEOUT_SECONDS)


async def _check_postgres(state: AppState) -> None:
    async with state.pool.connection(timeout=READINESS_TIMEOUT_SECONDS) as conn:
        await conn.execute("SELECT 1")


async def _check_redis(state: AppState) -> None:
    await state.redis.ping()


@router.get("/metrics")
async def metrics() -> Response:
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)
