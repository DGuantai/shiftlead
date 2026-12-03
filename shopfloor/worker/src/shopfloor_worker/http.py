"""A tiny HTTP server for /metrics and /healthz, so the worker needs no web framework."""

import asyncio
import contextlib

from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest

METRICS_PORT = 9100


async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        request_line = await asyncio.wait_for(reader.readline(), timeout=5)
        while (await asyncio.wait_for(reader.readline(), timeout=5)) not in (b"\r\n", b"\n", b""):
            pass
        parts = request_line.decode("latin-1").split()
        path = parts[1].split("?", 1)[0] if len(parts) >= 2 else ""
        if path == "/metrics":
            status, ctype, body = "200 OK", CONTENT_TYPE_LATEST, generate_latest(REGISTRY)
        elif path == "/healthz":
            status, ctype, body = "200 OK", "application/json", b'{"status":"ok"}'
        else:
            status, ctype, body = "404 Not Found", "application/json", b'{"detail":"not found"}'
        head = (
            f"HTTP/1.1 {status}\r\nContent-Type: {ctype}\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        )
        writer.write(head.encode("latin-1") + body)
        await writer.drain()
    except (TimeoutError, ConnectionError):
        pass
    finally:
        writer.close()
        with contextlib.suppress(ConnectionError):
            await writer.wait_closed()


async def start_metrics_server(port: int = METRICS_PORT) -> asyncio.Server:
    return await asyncio.start_server(_handle, host="0.0.0.0", port=port)
