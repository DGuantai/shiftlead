"""MCP server ``observability``: the agent's read-only view of Shopfloor's metrics and alerts.

Backend: the local Prometheus from ``make obs-up`` (SHIFTLEAD_PROMETHEUS_URL). Prometheus
already knows every alert rule and its state, so alerts come from there too.

Everything here is a GET to Prometheus' HTTP API: PromQL can read data but cannot
change anything. The limits are about cost: a careless query can return thousands
of series, so results are capped and time series are summarised, never dumped.

Run it:  make sl-mcp-obs   (speaks MCP over stdin/stdout; a client starts it)
"""

import logging
import math
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from shiftlead.config import get_settings
from shiftlead.mcp_servers._safety import MAX_WINDOW_MINUTES, cut, redact

MAX_SERIES = 20  # series returned by one query
TREND_POINTS = 8  # evenly spaced samples kept from a range query
MAX_RANGE_POINTS = 240  # Prometheus is asked for at most this many points per series
QUERY_TIMEOUT_S = 10
NO_DATA = (
    "No series matched. The metric name or labels may be wrong (try query_metrics with"
    " a bare metric name), or the target that reports it is down (see list_targets)."
)


def _num(value: str) -> float | None:
    """Prometheus sends numbers as strings, including 'NaN' and '+Inf'."""
    number = float(value)
    return None if math.isnan(number) or math.isinf(number) else number


def _round(value: float | None) -> float | None:
    """4 significant digits: enough to reason with, fewer tokens than 0.12345678901."""
    return None if value is None else float(f"{value:.4g}")


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _labels(metric: dict[str, str]) -> dict[str, str]:
    """Label values are written by the system being watched: redact and cut them."""
    return {k: cut(redact(v), 200) for k, v in metric.items()}


class PrometheusReader:
    """Read-only questions to Prometheus. Takes an httpx client so tests can fake the server."""

    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        response = self._http.get(path, params=params)
        body = response.json() if response.content else {}
        if response.status_code != 200 or body.get("status") != "success":
            # Prometheus explains bad PromQL here; the model needs that to fix its query.
            error = body.get("error") or f"HTTP {response.status_code}"
            raise ToolError(f"Prometheus refused the request: {redact(str(error))}")
        return body["data"]

    def alerts(self, include_inactive: bool) -> dict[str, Any]:
        groups = self._get("/api/v1/rules", {"type": "alert"})["groups"]
        rules = []
        for group in groups:
            for rule in group["rules"]:
                if rule["state"] == "inactive" and not include_inactive:
                    continue
                rules.append(
                    {
                        "alert": rule["name"],
                        "state": rule["state"],  # inactive, pending (waiting out `for`), firing
                        "severity": rule.get("labels", {}).get("severity"),
                        "expr": rule["query"],
                        "for_seconds": rule.get("duration", 0),
                        "description": rule.get("annotations", {}).get("description"),
                        "runbook_url": rule.get("annotations", {}).get("runbook_url"),
                        "instances": [
                            {
                                "state": a["state"],
                                "active_since": (a.get("activeAt") or "")[:19] + "Z",
                                "value": _round(_num(a["value"])) if a.get("value") else None,
                                "labels": _labels(a.get("labels", {})),
                                "summary": a.get("annotations", {}).get("summary"),
                            }
                            for a in rule.get("alerts", [])
                        ],
                    }
                )
        order = {"firing": 0, "pending": 1, "inactive": 2}
        rules.sort(key=lambda r: (order.get(r["state"], 3), r["alert"]))
        firing = [r["alert"] for r in rules if r["state"] == "firing"]
        pending = [r["alert"] for r in rules if r["state"] == "pending"]
        return {"firing": firing, "pending": pending, "rules": rules}

    def query(self, promql: str) -> dict[str, Any]:
        data = self._get("/api/v1/query", {"query": promql, "timeout": f"{QUERY_TIMEOUT_S}s"})
        if data["resultType"] == "scalar":
            ts, value = data["result"]
            return {"at": _iso(ts), "scalar": _round(_num(value))}
        if data["resultType"] != "vector":
            raise ToolError(f"Unexpected result type {data['resultType']!r}; use an instant query.")
        series = data["result"]
        return {
            "at": _iso(series[0]["value"][0]) if series else None,
            "note": None if series else NO_DATA,
            "series_total": len(series),
            "series_omitted": max(0, len(series) - MAX_SERIES),
            "series": [
                {"labels": _labels(s["metric"]), "value": _round(_num(s["value"][1]))}
                for s in series[:MAX_SERIES]
            ],
        }

    def query_range(self, promql: str, minutes: int) -> dict[str, Any]:
        minutes = min(minutes, MAX_WINDOW_MINUTES)
        end = datetime.now(UTC).timestamp()
        start = end - minutes * 60
        step = max(5, math.ceil(minutes * 60 / MAX_RANGE_POINTS))
        data = self._get(
            "/api/v1/query_range",
            {
                "query": promql,
                "start": start,
                "end": end,
                "step": f"{step}s",
                "timeout": f"{QUERY_TIMEOUT_S}s",
            },
        )
        series = data["result"]
        return {
            "window": f"{_iso(start)} to {_iso(end)}",
            "step_seconds": step,
            "note": None if series else NO_DATA,
            "series_total": len(series),
            "series_omitted": max(0, len(series) - MAX_SERIES),
            "series": [_summarise(s) for s in series[:MAX_SERIES]],
        }

    def targets(self) -> list[dict[str, Any]]:
        active = self._get("/api/v1/targets", {"state": "active"})["activeTargets"]
        return sorted(
            (
                {
                    "job": t["labels"].get("job"),
                    "instance": t["labels"].get("instance"),
                    "health": t["health"],  # up, down, unknown (not scraped yet)
                    "last_scrape": None
                    if t["lastScrape"].startswith("0001-")
                    else t["lastScrape"][:19] + "Z",
                    "last_error": cut(redact(t["lastError"]), 300) or None,
                }
                for t in active
            ),
            key=lambda t: (str(t["job"]), str(t["instance"])),
        )


def _summarise(series: dict[str, Any]) -> dict[str, Any]:
    """Turn hundreds of points into first/last/min/max/mean plus a few samples (the trend)."""
    points = [(ts, _num(v)) for ts, v in series["values"]]
    numbers = [v for _, v in points if v is not None]
    if not numbers:
        return {"labels": _labels(series["metric"]), "points": len(points), "all_missing": True}
    picks = sorted({round(i * (len(points) - 1) / (TREND_POINTS - 1)) for i in range(TREND_POINTS)})
    flat = min(numbers) == max(numbers)
    return {
        "labels": _labels(series["metric"]),
        "points": len(points),
        "first": {"at": _iso(points[0][0]), "value": _round(points[0][1])},
        "last": {"at": _iso(points[-1][0]), "value": _round(points[-1][1])},
        "min": _round(min(numbers)),
        "max": _round(max(numbers)),
        "mean": _round(sum(numbers) / len(numbers)),
        # A flat line needs no samples: min == max already says it all.
        "trend": None if flat else [[_iso(points[i][0]), _round(points[i][1])] for i in picks],
    }


READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

PromQL = Annotated[str, Field(min_length=1, max_length=1000)]


def build_server(reader: PrometheusReader | None = None) -> MCPServer:
    """Create the MCP server. Tests pass a reader whose httpx client talks to a fake."""
    server = MCPServer(
        "observability",
        instructions=(
            "Read-only view of Shopfloor's monitoring: alert rules and their state, scrape"
            " targets, and PromQL queries against Prometheus. Start with get_alerts."
        ),
    )
    cached: list[PrometheusReader] = [reader] if reader else []

    def get_reader() -> PrometheusReader:
        if not cached:
            http = httpx.Client(base_url=get_settings().prometheus_url, timeout=QUERY_TIMEOUT_S + 5)
            cached.append(PrometheusReader(http))
        return cached[0]

    @contextmanager
    def http_errors() -> Iterator[None]:
        """Connection problems become a readable ToolError (other errors stay hidden)."""
        try:
            yield
        except httpx.HTTPError as exc:
            raise ToolError(
                f"Cannot reach Prometheus at {get_settings().prometheus_url} ({exc})."
                " Is the monitoring stack running (make obs-up)?"
            ) from exc

    @server.tool(annotations=READ_ONLY)
    def get_alerts(include_inactive: bool = False) -> dict[str, Any]:
        """Alert rules that are firing or pending, with their PromQL, severity, runbook
        link, and each instance's labels, value and start time.

        pending = the condition is true but has not lasted the rule's `for` time yet.
        Set include_inactive=true to also see every rule that is quiet (useful to learn
        what is being watched).
        """
        with http_errors():
            return get_reader().alerts(include_inactive)

    @server.tool(annotations=READ_ONLY)
    def query_metrics(promql: PromQL) -> dict[str, Any]:
        """Run an instant PromQL query: the value of each series right now.

        Examples: up · max(queue_lag) · sum by (status) (rate(http_requests_total[1m]))
        · process_resident_memory_bytes{job="api"}. At most 20 series are returned;
        aggregate (sum/max by ...) if there are more.
        """
        with http_errors():
            return get_reader().query(promql)

    @server.tool(annotations=READ_ONLY)
    def query_metrics_range(
        promql: PromQL,
        minutes: Annotated[int, Field(ge=1, le=MAX_WINDOW_MINUTES)] = 30,
    ) -> dict[str, Any]:
        """Run a PromQL query over the last `minutes` and summarise each series:
        first, last, min, max, mean and 8 evenly spaced samples (trend).

        Use it to see when something changed: e.g. max(queue_lag),
        histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket[1m]))).
        """
        with http_errors():
            return get_reader().query_range(promql, minutes)

    @server.tool(annotations=READ_ONLY)
    def list_targets() -> list[dict[str, Any]]:
        """Every endpoint Prometheus scrapes (api, each worker, itself): health up/down
        and the last scrape error. A target that is down cannot report metrics, so its
        other numbers go stale or disappear.
        """
        with http_errors():
            return get_reader().targets()

    return server


def main() -> None:
    logging.getLogger("httpx").setLevel(logging.WARNING)  # no per-request lines on stderr
    build_server().run()  # stdio: the client starts this process and talks over stdin/stdout


if __name__ == "__main__":
    main()
