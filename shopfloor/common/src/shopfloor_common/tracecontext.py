"""Minimal W3C trace-context handling.

We do not run distributed tracing (ADR-0004). We only parse the trace id out of
an incoming ``traceparent`` header so that log lines can be correlated with a
caller's trace, and so the header can be carried through the stream untouched.
"""

import re

_TRACEPARENT = re.compile(r"^([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")
_INVALID_TRACE_ID = "0" * 32
_INVALID_SPAN_ID = "0" * 16


def parse_traceparent(value: str | None) -> str | None:
    """Return the trace id from a ``traceparent`` value, or None if it is absent or invalid."""
    if not value:
        return None
    match = _TRACEPARENT.match(value.strip().lower())
    if match is None:
        return None
    version, trace_id, span_id, _flags = match.groups()
    if version == "ff" or trace_id == _INVALID_TRACE_ID or span_id == _INVALID_SPAN_ID:
        return None
    return trace_id
