"""HTTP metrics and request context middleware."""

import logging
import time
from typing import Any

from prometheus_client import Counter, Gauge, Histogram
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from shopfloor_common.logging import error_text, log_event, trace_id_var
from shopfloor_common.tracecontext import parse_traceparent

logger = logging.getLogger("shopfloor.api")

HTTP_REQUESTS = Counter(
    "http_requests_total", "HTTP requests handled", ["route", "method", "status"]
)
HTTP_LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency",
    ["route", "method", "status"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.5, 1.0, 2.5, 5.0, 10.0),
)
PRODUCT_CACHE_ITEMS = Gauge("product_cache_items", "Entries in the in-process product cache")
ORDERS_CREATED = Counter("orders_created_total", "Orders accepted and stored")
ORDERS_ENQUEUE_FAILED = Counter(
    "orders_enqueue_failed_total", "Orders stored but not written to the stream"
)


class RequestContextMiddleware:
    """Records per-route metrics, sets the log trace id, and turns crashes into 500s."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers") or [])
        traceparent = headers.get(b"traceparent", b"").decode("latin-1")
        token = trace_id_var.set(parse_traceparent(traceparent))
        status = 500
        started = False
        start = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status, started
            if message["type"] == "http.response.start":
                status = message["status"]
                started = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            status = 500
            log_event(
                logger,
                "http.unhandled_error",
                "unhandled error while serving request",
                level=logging.ERROR,
                exc_info=True,
                error=error_text(exc),
                path=scope.get("path"),
            )
            if not started:
                await _send_500(send)
        finally:
            route = _route_template(scope)
            labels = (route, scope.get("method", ""), str(status))
            HTTP_REQUESTS.labels(*labels).inc()
            HTTP_LATENCY.labels(*labels).observe(time.perf_counter() - start)
            trace_id_var.reset(token)


def _route_template(scope: Scope) -> str:
    """The matched route's template (``/orders/{order_id}``), to keep label cardinality low."""
    route: Any = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "unmatched"


async def _send_500(send: Send) -> None:
    body = b'{"detail":"internal server error"}'
    await send(
        {
            "type": "http.response.start",
            "status": 500,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
