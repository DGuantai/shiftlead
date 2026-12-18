"""observability against a fake Prometheus (httpx.MockTransport): no network needed."""

import asyncio
import json
from typing import Any

import httpx
import pytest
from mcp import Client

from shiftlead.mcp_servers.observability import (
    MAX_RANGE_POINTS,
    MAX_SERIES,
    PrometheusReader,
    build_server,
)

T0 = 1_797_580_000.0


def ok(data: Any) -> httpx.Response:
    return httpx.Response(200, json={"status": "success", "data": data})


RULES = {
    "groups": [
        {
            "name": "shopfloor",
            "rules": [
                {
                    "name": "ApiHighLatency",
                    "state": "inactive",
                    "query": "histogram_quantile(...) > 0.5",
                    "duration": 120,
                    "labels": {"severity": "ticket"},
                    "annotations": {"description": "slow"},
                    "alerts": [],
                },
                {
                    "name": "WorkerReplicasMissing",
                    "state": "pending",
                    "query": '(count(up{job="worker"} == 1) or vector(0)) < 2',
                    "duration": 60,
                    "labels": {"severity": "page"},
                    "annotations": {"runbook_url": "https://example/worker-not-consuming.md"},
                    "alerts": [
                        {
                            "state": "pending",
                            "activeAt": "2026-12-18T07:51:40.123456Z",
                            "value": "0e+00",
                            "labels": {"alertname": "WorkerReplicasMissing"},
                            "annotations": {"summary": "Only 0 of 2 workers are healthy"},
                        }
                    ],
                },
                {
                    "name": "ApiDown",
                    "state": "firing",
                    "query": 'up{job="api"} == 0',
                    "duration": 30,
                    "labels": {"severity": "page"},
                    "annotations": {},
                    "alerts": [
                        {
                            "state": "firing",
                            "activeAt": "2026-12-18T07:51:50Z",
                            "value": "0e+00",
                            "labels": {"instance": "api:8000", "job": "api"},
                            "annotations": {"summary": "The api is not answering /metrics"},
                        }
                    ],
                },
            ],
        }
    ]
}


class FakePrometheus:
    """Answers like Prometheus' HTTP API and records what it was asked."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.vector: list[dict[str, Any]] = []
        self.matrix: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        query = request.url.params.get("query", "")
        if path == "/api/v1/rules":
            return ok(RULES)
        if path == "/api/v1/query" and "(" in query and query.count("(") != query.count(")"):
            return httpx.Response(
                400,
                json={"status": "error", "errorType": "bad_data", "error": "parse error"},
            )
        if path == "/api/v1/query":
            return ok({"resultType": "vector", "result": self.vector})
        if path == "/api/v1/query_range":
            return ok({"resultType": "matrix", "result": self.matrix})
        if path == "/api/v1/targets":
            return ok(
                {
                    "activeTargets": [
                        {
                            "labels": {"job": "worker", "instance": "172.18.0.7:9100"},
                            "health": "down",
                            "lastScrape": "2026-12-18T07:52:26.5Z",
                            "lastError": "connection refused",
                        },
                        {
                            "labels": {"job": "api", "instance": "api:8000"},
                            "health": "unknown",
                            "lastScrape": "0001-01-01T00:00:00Z",
                            "lastError": "",
                        },
                    ]
                }
            )
        return httpx.Response(404)


@pytest.fixture
def prom() -> FakePrometheus:
    return FakePrometheus()


@pytest.fixture
def reader(prom: FakePrometheus) -> PrometheusReader:
    return PrometheusReader(
        httpx.Client(base_url="http://prom", transport=httpx.MockTransport(prom))
    )


def test_alerts_show_firing_first_and_hide_quiet_rules(reader):
    result = reader.alerts(include_inactive=False)
    assert result["firing"] == ["ApiDown"]
    assert result["pending"] == ["WorkerReplicasMissing"]
    assert [r["alert"] for r in result["rules"]] == ["ApiDown", "WorkerReplicasMissing"]
    worker = result["rules"][1]
    assert worker["runbook_url"] == "https://example/worker-not-consuming.md"
    assert worker["instances"][0]["active_since"] == "2026-12-18T07:51:40Z"
    assert worker["instances"][0]["summary"] == "Only 0 of 2 workers are healthy"


def test_alerts_can_include_quiet_rules(reader):
    rules = reader.alerts(include_inactive=True)["rules"]
    assert rules[-1]["alert"] == "ApiHighLatency"
    assert rules[-1]["state"] == "inactive"


def test_instant_query_caps_series_and_rounds(reader, prom):
    prom.vector = [
        {"metric": {"job": "worker", "instance": f"w{i}"}, "value": [T0, "3.14159265"]}
        for i in range(MAX_SERIES + 5)
    ]
    result = reader.query("up")
    assert result["series_total"] == MAX_SERIES + 5
    assert result["series_omitted"] == 5
    assert len(result["series"]) == MAX_SERIES
    assert result["series"][0]["value"] == 3.142


def test_empty_result_explains_itself(reader):
    result = reader.query("nope_metric")
    assert result["series"] == []
    assert "No series matched" in result["note"]


def test_label_values_are_redacted(reader, prom):
    prom.vector = [{"metric": {"dsn": "postgresql://u:hunter2@db/x"}, "value": [T0, "1"]}]
    assert "hunter2" not in json.dumps(reader.query("x"))


def test_range_query_is_summarised_not_dumped(reader, prom):
    values = [[T0 + 5 * i, str(i)] for i in range(100)]
    prom.matrix = [{"metric": {"__name__": "queue_lag"}, "values": values}]
    result = reader.query_range("max(queue_lag)", minutes=30)
    series = result["series"][0]
    assert (series["first"]["value"], series["last"]["value"]) == (0, 99)
    assert (series["min"], series["max"], series["mean"]) == (0, 99, 49.5)
    assert len(series["trend"]) == 8
    assert series["trend"][0][1] == 0 and series["trend"][-1][1] == 99


def test_flat_series_has_no_trend_and_nan_is_ignored(reader, prom):
    values = [[T0, "NaN"], [T0 + 5, "1"], [T0 + 10, "1"]]
    prom.matrix = [{"metric": {}, "values": values}]
    series = reader.query_range("up", 5)["series"][0]
    assert series["trend"] is None
    assert series["mean"] == 1


def test_range_step_keeps_point_count_bounded(reader, prom):
    reader.query_range("up", minutes=360)
    step = prom.requests[-1].url.params["step"]
    assert int(step.rstrip("s")) * MAX_RANGE_POINTS >= 360 * 60


def test_targets_report_health_and_errors(reader):
    targets = reader.targets()
    assert [t["job"] for t in targets] == ["api", "worker"]
    assert targets[0]["last_scrape"] is None
    assert targets[1] == {
        "job": "worker",
        "instance": "172.18.0.7:9100",
        "health": "down",
        "last_scrape": "2026-12-18T07:52:26Z",
        "last_error": "connection refused",
    }


# --- through the MCP protocol (in-process client) -------------------------------


def call(server, tool: str, args: dict[str, Any]):
    async def run():
        async with Client(server) as mcp_client:
            return await mcp_client.call_tool(tool, args)

    return asyncio.run(run())


def test_every_tool_is_marked_read_only(reader):
    async def run():
        async with Client(build_server(reader)) as mcp_client:
            return await mcp_client.list_tools()

    tools = asyncio.run(run()).tools
    assert {t.name for t in tools} == {
        "get_alerts",
        "query_metrics",
        "query_metrics_range",
        "list_targets",
    }
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)


def test_bad_promql_error_reaches_the_model(reader):
    result = call(build_server(reader), "query_metrics", {"promql": "sum(rate(x[1m]"})
    assert result.is_error
    assert "Prometheus refused the request: parse error" in result.content[0].text


def test_prometheus_down_gives_a_hint(prom):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    down = PrometheusReader(
        httpx.Client(base_url="http://prom", transport=httpx.MockTransport(refuse))
    )
    result = call(build_server(down), "get_alerts", {})
    assert result.is_error
    assert "make obs-up" in result.content[0].text


def test_window_limit_is_in_the_schema(reader):
    result = call(build_server(reader), "query_metrics_range", {"promql": "up", "minutes": 9999})
    assert result.is_error
