"""Start an MCP server the way a real client does (as a subprocess over stdio) and call its tools.

Usage:  make sl-smoke-docker
It proves the server starts, lists its tools, and answers each one, end to end.
"""

import asyncio
import json
import sys

from mcp import Client
from mcp.client.stdio import StdioServerParameters

SERVERS = {
    "docker": "shiftlead.mcp_servers.docker_readonly",
}


def _show(title: str, result: object) -> None:
    print(f"\n=== {title}")
    content = getattr(result, "structured_content", None)
    if content is not None and "result" in content and not isinstance(content["result"], str):
        print(json.dumps(content["result"], indent=2)[:3000])
    else:
        for block in getattr(result, "content", []):
            print(getattr(block, "text", block)[:3000])
    if getattr(result, "is_error", False):
        print("(tool returned an error)")


async def smoke_docker() -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", SERVERS["docker"]])
    async with Client(params) as client:
        tools = await client.list_tools()
        print("tools:", ", ".join(t.name for t in tools.tools))

        listing = await client.call_tool("list_containers", {})
        _show("list_containers", listing)
        rows = (listing.structured_content or {}).get("result") or []
        if not rows:
            print("\nNo containers in the project. Run `make up` first.")
            return
        first = rows[0]["name"]
        _show(
            f"inspect_container {first}",
            await client.call_tool("inspect_container", {"name": first}),
        )
        _show(
            f"container_logs {first} (last 10)",
            await client.call_tool("container_logs", {"name": first, "tail": 10}),
        )
        _show("recent_events (last 30 min)", await client.call_tool("recent_events", {}))
        _show(
            "scope check: a container outside the project must be refused",
            await client.call_tool("inspect_container", {"name": "not-a-shopfloor-container"}),
        )


def main() -> None:
    target = sys.argv[1] if len(sys.argv) > 1 else "docker"
    if target != "docker":
        sys.exit(f"unknown server {target!r}; choose from: {', '.join(SERVERS)}")
    asyncio.run(smoke_docker())


if __name__ == "__main__":
    main()
