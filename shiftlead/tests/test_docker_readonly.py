"""docker-readonly against a fake Docker client: no Docker needed, so CI can run it."""

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from docker.errors import APIError
from mcp import Client

from shiftlead.mcp_servers.docker_readonly import (
    PROJECT_LABEL,
    SERVICE_LABEL,
    DockerReader,
    build_server,
)

NOW = int(datetime.now(UTC).timestamp())


class FakeContainer:
    def __init__(
        self, name: str, project: str, service: str, attrs: dict[str, Any], logs: str = ""
    ):
        self.name = name
        self.labels = {PROJECT_LABEL: project, SERVICE_LABEL: service}
        self.attrs = attrs
        self._logs = logs
        self.logs_kwargs: dict[str, Any] = {}

    def logs(self, **kwargs: Any) -> bytes:
        self.logs_kwargs = kwargs
        lines = self._logs.splitlines()
        return "\n".join(lines[-kwargs["tail"] :]).encode()


class FakeContainers:
    def __init__(self, containers: list[FakeContainer]):
        self._containers = containers

    def list(self, all: bool, filters: dict[str, str]) -> list[FakeContainer]:
        # Like a buggy filter: returns everything. DockerReader must still scope.
        return self._containers


class FakeClient:
    def __init__(self, containers: list[FakeContainer], events: list[dict[str, Any]] | None = None):
        self.containers = FakeContainers(containers)
        self._events = events or []
        self.fail_with: Exception | None = None

    def events(self, **kwargs: Any) -> list[dict[str, Any]]:
        if self.fail_with:
            raise self.fail_with
        return self._events


def event(action: str, name: str, exit_code: str | None = None, at: int = NOW) -> dict[str, Any]:
    attributes = {"name": name, SERVICE_LABEL: name.split("-")[1]}
    if exit_code:
        attributes["exitCode"] = exit_code
    return {"Type": "container", "Action": action, "time": at, "Actor": {"Attributes": attributes}}


API_ATTRS = {
    "RestartCount": 0,
    "State": {
        "Status": "running",
        "ExitCode": 0,
        "OOMKilled": False,
        "StartedAt": "2026-12-17T16:09:13.463537769Z",
        "FinishedAt": "0001-01-01T00:00:00Z",
        "Health": {
            "Status": "healthy",
            "Log": [{"Start": "2026-12-17T16:09:31.1Z", "ExitCode": 0, "Output": "ok"}] * 5,
        },
    },
    "Config": {
        "Image": "shopfloor-api:0.1.0",
        "Env": [
            "DATABASE_URL=postgresql://shopfloor:hunter2@toxiproxy:15432/shopfloor",
            "LOG_LEVEL=INFO",
        ],
    },
    "HostConfig": {"Memory": 256 * 1024 * 1024, "RestartPolicy": {"Name": "unless-stopped"}},
}
WORKER_ATTRS = {
    "RestartCount": 7,
    "State": {"Status": "restarting", "ExitCode": 78, "OOMKilled": False, "StartedAt": ""},
    "Config": {"Image": "shopfloor-worker:0.1.0", "Env": ["WORKER_BATCH_SIZE=abc"]},
    "HostConfig": {},
}
API_LOGS = "\n".join(
    [f'2026-12-17T16:00:{i:02d}Z {{"event": "http.request", "n": {i}}}' for i in range(50)]
    + ['2026-12-17T16:01:00Z {"event": "db.error", "dsn": "postgresql://u:hunter2@pg/x"}']
)


@pytest.fixture
def client() -> FakeClient:
    return FakeClient(
        [
            FakeContainer("shopfloor-api-1", "shopfloor", "api", API_ATTRS, API_LOGS),
            FakeContainer("shopfloor-worker-1", "shopfloor", "worker", WORKER_ATTRS),
            FakeContainer("billing-db-1", "billing", "db", WORKER_ATTRS, "secret billing data"),
        ],
        events=[
            event("create", "shopfloor-worker-1", at=NOW - 29 * 60),
            *[
                e
                for _ in range(30)
                for e in (
                    event("start", "shopfloor-worker-1"),
                    event("die", "shopfloor-worker-1", "78"),
                )
            ],
            event("exec_start: python -c ...", "shopfloor-api-1"),
            event("health_status: healthy", "shopfloor-api-1"),
        ],
    )


@pytest.fixture
def reader(client: FakeClient) -> DockerReader:
    return DockerReader(client, "shopfloor")


def test_lists_only_the_project_even_if_the_filter_fails(reader):
    rows = reader.list_containers()
    assert [r["name"] for r in rows] == ["shopfloor-api-1", "shopfloor-worker-1"]
    worker = rows[1]
    assert (worker["status"], worker["restart_count"], worker["exit_code"]) == ("restarting", 7, 78)
    assert worker["started_at"] is None


def test_other_projects_are_not_found(reader):
    with pytest.raises(Exception, match="No container named 'billing-db-1'") as info:
        reader.container_logs("billing-db-1", 15, 10, None)
    assert "billing" not in str(info.value).split("Known containers:")[1]


def test_inspect_redacts_env_and_keeps_last_three_health_checks(reader):
    details = reader.inspect_container("shopfloor-api-1")
    assert (
        details["env"]["DATABASE_URL"]
        == "postgresql://shopfloor:[redacted]@toxiproxy:15432/shopfloor"
    )
    assert details["memory_limit_mb"] == 256
    assert details["finished_at"] is None
    assert len(details["recent_health_checks"]) == 3


def test_logs_are_capped_wrapped_and_redacted(reader, client):
    out = reader.container_logs("shopfloor-api-1", since_minutes=15, tail=5, contains=None)
    assert "5 lines shown" in out
    assert "<untrusted_data" in out
    assert "hunter2" not in out
    api = client.containers.list(all=True, filters={})[0]
    assert api.logs_kwargs["tail"] == 5
    assert api.logs_kwargs["timestamps"] is True


def test_logs_filter_scans_wider_then_keeps_matches(reader, client):
    out = reader.container_logs("shopfloor-api-1", 15, 10, contains="DB.ERROR")
    assert "1 lines shown" in out
    assert '"event": "db.error"' in out
    api = client.containers.list(all=True, filters={})[0]
    assert api.logs_kwargs["tail"] == 5000


def test_events_drop_healthcheck_noise_and_count_crash_loops(reader):
    result = reader.recent_events(30)
    assert result["counts"]["shopfloor-worker-1"] == {"create": 1, "start": 30, "die": 30}
    assert result["counts"]["shopfloor-api-1"] == {"health_status: healthy": 1}
    assert result["events_omitted"] == 62 - 50
    assert len(result["latest_events"]) == 50
    assert all(not e["action"].startswith("exec_") for e in result["latest_events"])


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
        "list_containers",
        "inspect_container",
        "container_logs",
        "recent_events",
    }
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)


def test_limits_are_enforced_by_the_schema(reader):
    result = call(build_server(reader), "container_logs", {"name": "shopfloor-api-1", "tail": 1000})
    assert result.is_error
    assert "less than or equal to 200" in result.content[0].text


def test_docker_errors_reach_the_model_redacted(reader, client):
    client.fail_with = APIError("boom for postgresql://u:hunter2@pg/x")
    result = call(build_server(reader), "recent_events", {})
    assert result.is_error
    text = result.content[0].text
    assert "Docker error" in text
    assert "hunter2" not in text


def test_unknown_container_error_is_readable(reader):
    result = call(build_server(reader), "inspect_container", {"name": "nope"})
    assert result.is_error
    assert "Known containers: shopfloor-api-1, shopfloor-worker-1" in result.content[0].text


def test_events_say_when_docker_history_is_cut_short(client):
    # Docker's buffer only reaches back 2 minutes, but we asked for 30.
    client._events = [event("die", "shopfloor-worker-1", "78", at=NOW - 120)]
    result = DockerReader(client, "shopfloor").recent_events(30)
    assert result["history_possibly_truncated"] is True
    assert "lower bound" in result["note"]
    assert "restart_count" in result["note"]


def test_events_not_truncated_when_history_reaches_the_window_start(reader):
    result = reader.recent_events(30)  # the fixture's first event is 29 min old
    assert result["history_possibly_truncated"] is False
    assert result["note"] is None
