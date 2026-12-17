"""Stand-in for the Investigator: receives Alertmanager webhooks and logs them.

One JSON line per alert on stdout (read them with `make obs-alerts`). Standard
library only, so it needs no image of its own. Replaced by the real agent's
endpoint later; the payload format stays the same.
"""

import json
import sys
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer


class AlertHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 (name required by http.server)
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length))
        except json.JSONDecodeError:
            self.send_response(400)
            self.end_headers()
            return

        for alert in payload.get("alerts", []):
            line = {
                "received_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "status": alert.get("status"),  # firing | resolved
                "alertname": alert.get("labels", {}).get("alertname"),
                "severity": alert.get("labels", {}).get("severity"),
                "labels": alert.get("labels", {}),
                "summary": alert.get("annotations", {}).get("summary"),
                "runbook_url": alert.get("annotations", {}).get("runbook_url"),
                "starts_at": alert.get("startsAt"),
            }
            print(json.dumps(line), flush=True)

        self.send_response(200)
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        # Health check endpoint for Docker.
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok\n")

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass  # keep stdout for alerts only


if __name__ == "__main__":
    print("webhook-stub listening on :8080", file=sys.stderr, flush=True)
    HTTPServer(("0.0.0.0", 8080), AlertHandler).serve_forever()