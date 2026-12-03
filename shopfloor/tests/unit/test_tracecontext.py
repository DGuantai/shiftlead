import pytest

from shopfloor_common.tracecontext import parse_traceparent

VALID = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


def test_traceparent_valid_header_yields_trace_id():
    assert parse_traceparent(VALID) == "4bf92f3577b34da6a3ce929d0e0e4736"


def test_traceparent_is_case_and_whitespace_tolerant():
    assert parse_traceparent(f"  {VALID.upper()} ") == "4bf92f3577b34da6a3ce929d0e0e4736"


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "garbage",
        "00-4bf92f3577b34da6a3ce929d0e0e473-00f067aa0ba902b7-01",  # short trace id
        "00-00000000000000000000000000000000-00f067aa0ba902b7-01",  # all-zero trace id
        "00-4bf92f3577b34da6a3ce929d0e0e4736-0000000000000000-01",  # all-zero span id
        "ff-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",  # forbidden version
    ],
)
def test_traceparent_invalid_is_ignored(value):
    assert parse_traceparent(value) is None
