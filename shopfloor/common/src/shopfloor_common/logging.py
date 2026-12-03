"""Structured JSON logging with stable event names (ADR-0004).

Every line is one JSON object with ``ts, level, service, version, event, msg``
plus any extra fields passed to :func:`log_event`. ``event`` is a contract:
dashboards, alerts and runbooks search for it, so do not rename events casually.
"""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)

_CORE_KEYS = ("ts", "level", "service", "version", "event", "msg")
UNSTRUCTURED_EVENT = "log.unstructured"


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str, version: str) -> None:
        super().__init__()
        self._service = service
        self._version = version

    def format(self, record: logging.LogRecord) -> str:
        event = getattr(record, "event", None)
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname.lower(),
            "service": self._service,
            "version": self._version,
            "event": event or UNSTRUCTURED_EVENT,
            "msg": record.getMessage(),
        }
        if not event:
            payload["logger"] = record.name
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            for key, value in fields.items():
                if key not in _CORE_KEYS and value is not None:
                    payload[key] = value
        trace_id = trace_id_var.get()
        if trace_id and "trace_id" not in payload:
            payload["trace_id"] = trace_id
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            payload.setdefault("error", f"{type(exc).__name__}: {exc}")
            payload["stack"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, separators=(",", ":"))


def configure_logging(service: str, version: str, level: str = "INFO") -> None:
    """Send every log record, including uvicorn's and psycopg's, to stdout as JSON."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service, version))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lib_logger = logging.getLogger(name)
        lib_logger.handlers.clear()
        lib_logger.propagate = True


def log_event(
    logger: logging.Logger,
    event: str,
    msg: str,
    *,
    level: int = logging.INFO,
    exc_info: bool = False,
    **fields: Any,
) -> None:
    """Log one structured event. ``fields`` become top-level JSON keys."""
    logger.log(level, msg, extra={"event": event, "fields": fields}, exc_info=exc_info)


def error_text(exc: BaseException) -> str:
    """A short, single-line description of an exception for the ``error`` field."""
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__
