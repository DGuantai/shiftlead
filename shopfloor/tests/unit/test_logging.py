import json
import logging
from typing import Any

from shopfloor_common.logging import JsonFormatter, log_event, trace_id_var


def _render(record: logging.LogRecord) -> dict[str, Any]:
    line: dict[str, Any] = json.loads(JsonFormatter("api", "1.2.3").format(record))
    return line


def _capture(fn) -> logging.LogRecord:
    records: list[logging.LogRecord] = []

    class _Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger = logging.getLogger("test.capture")
    logger.handlers[:] = [_Keep()]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    fn(logger)
    assert len(records) == 1
    return records[0]


def test_json_log_shape():
    record = _capture(
        lambda log: log_event(log, "order.created", "order stored", order_id="abc", lines=2)
    )
    line = _render(record)
    assert {"ts", "level", "service", "version", "event", "msg"} <= line.keys()
    assert line["service"] == "api"
    assert line["version"] == "1.2.3"
    assert line["event"] == "order.created"
    assert line["level"] == "info"
    assert line["order_id"] == "abc"
    assert line["lines"] == 2
    assert line["ts"].endswith("Z")


def test_fields_cannot_overwrite_core_keys():
    record = _capture(lambda log: log_event(log, "x.y", "m", version="evil", service="evil"))
    line = _render(record)
    assert line["version"] == "1.2.3"
    assert line["service"] == "api"


def test_trace_id_comes_from_context():
    token = trace_id_var.set("4bf92f3577b34da6a3ce929d0e0e4736")
    try:
        record = _capture(lambda log: log_event(log, "order.created", "m"))
        line = _render(record)
    finally:
        trace_id_var.reset(token)
    assert line["trace_id"] == "4bf92f3577b34da6a3ce929d0e0e4736"


def test_library_logs_are_marked_unstructured():
    record = _capture(lambda log: log.warning("something from a library"))
    line = _render(record)
    assert line["event"] == "log.unstructured"
    assert line["logger"] == "test.capture"


def test_exceptions_become_error_and_stack():
    def emit(log: logging.Logger) -> None:
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            log_event(log, "x.failed", "failed", level=logging.ERROR, exc_info=True)

    line = _render(_capture(emit))
    assert line["error"] == "RuntimeError: boom"
    assert "Traceback" in line["stack"]
