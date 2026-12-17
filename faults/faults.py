"""Fault injector for the local Shopfloor stack (scenarios in docs/scenarios/).

    python3 faults/faults.py inject S03     break something on purpose
    python3 faults/faults.py reset S03      put it back
    python3 faults/faults.py reset all      put everything back
    python3 faults/faults.py status         what is currently broken

Add --dry-run to print the commands instead of running them.

Works only against the local Docker Compose stack: every action goes through
`docker compose` for the shopfloor project or the Toxiproxy API on localhost.
Standard library only. Does not change any file in shopfloor/.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SHOPFLOOR = ROOT / "shopfloor"
COMPOSE = ["docker", "compose", "--project-directory", str(SHOPFLOOR),
           "-f", str(SHOPFLOOR / "compose.yaml")]
TOXIPROXY = "http://localhost:8474"
NETWORK = "shopfloor_default"
SCAN_CONTAINER = "shiftlead-fault-s02-scan"
K6_IMAGE = "grafana/k6:1.4.0"  # same image Shopfloor's own load tests use
S03_TOXIC = "s03_postgres_latency"
S05_BAD_TAG = "9.9.9-missing"

DRY_RUN = False


def say(message: str) -> None:
    """Report what happened, unless this is a dry run (then nothing happened)."""
    if not DRY_RUN:
        print(message, flush=True)


# --- helpers ----------------------------------------------------------------

def run(cmd: list[str], env: dict[str, str] | None = None, check: bool = True,
        stdin: str | None = None, quiet: bool = False,
        secret: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run a command, echoing it first (with `secret` masked). `env` adds
    variables on top of ours."""
    if not quiet:
        shown = [f"{k}={v}" for k, v in (env or {}).items()]
        shown += ["pw=********" if secret and arg == f"pw={secret}" else arg for arg in cmd]
        print("$ " + " ".join(shown), flush=True)
    if DRY_RUN:
        return subprocess.CompletedProcess(cmd, 0, "", "")
    result = subprocess.run(cmd, env={**os.environ, **(env or {})}, text=True,
                            input=stdin, capture_output=True)
    if check and result.returncode != 0:
        sys.exit(f"command failed ({result.returncode}):\n{result.stderr.strip()}")
    return result


def compose(*args: str, env: dict[str, str] | None = None,
            check: bool = True) -> subprocess.CompletedProcess[str]:
    return run([*COMPOSE, *args], env=env, check=check)


def psql(sql: str, password: str | None = None) -> str:
    """Run SQL inside the postgres container as the shopfloor user over the
    local socket (no password needed there). `password` becomes :'pw'."""
    var_args = ["-v", f"pw={password}"] if password else []
    result = run([*COMPOSE, "exec", "-T", "postgres", "psql", "-U", "shopfloor",
                  "-d", "shopfloor", "-v", "ON_ERROR_STOP=1", "-qAt", *var_args],
                 stdin=sql, secret=password)
    return result.stdout.strip()


def toxiproxy(method: str, path: str, body: dict[str, Any] | None = None,
              quiet: bool = False) -> Any:
    if not quiet:
        print(f"$ {method} {TOXIPROXY}{path} {json.dumps(body) if body else ''}",
              flush=True)
    if DRY_RUN:
        return None
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(f"{TOXIPROXY}{path}", data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        if exc.code == 404 and method == "DELETE":
            return None  # already gone: resetting twice is fine
        if exc.code == 409:
            print("  (already there)")
            return None
        raise


def env_file_value(name: str) -> str:
    """Read one value from shopfloor/.env (local-only file, gitignored)."""
    for line in (SHOPFLOOR / ".env").read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == name:
            return value.strip()
    sys.exit(f"{name} not found in shopfloor/.env")


def preflight() -> None:
    if DRY_RUN:
        return
    ok = subprocess.run(["docker", "network", "inspect", NETWORK],
                        capture_output=True).returncode == 0
    if not ok:
        sys.exit("Shopfloor isn't running. Run `make up` first.")


# --- scenarios --------------------------------------------------------------
# Each scenario has inject() and reset(). Reset must be safe to run any time,
# even if the fault was never injected.

def s01_inject() -> None:
    compose("up", "-d", "--no-deps", "--no-build", "worker",
            env={"WORKER_BATCH_SIZE": "abc"})


def s01_reset() -> None:
    # Without the override, compose uses shopfloor/.env again and recreates.
    compose("up", "-d", "--no-deps", "--no-build", "--wait", "worker")


def s02_inject() -> None:
    compose("up", "-d", "--no-deps", "--no-build", "--wait", "api",
            env={"CACHE_MAX_ITEMS": "0"})
    run(["docker", "rm", "-f", SCAN_CONTAINER], check=False)
    run(["docker", "run", "-d", "--name", SCAN_CONTAINER, "--network", NETWORK,
         "-e", "BASE_URL=http://api:8000",
         "-v", f"{ROOT / 'faults' / 'load'}:/scripts:ro",
         K6_IMAGE, "run", "--quiet", "/scripts/product-scan.js"])
    say(f"product-scan load running in the background (docker logs -f {SCAN_CONTAINER})")


def s02_reset() -> None:
    run(["docker", "rm", "-f", SCAN_CONTAINER], check=False)
    compose("up", "-d", "--no-deps", "--no-build", "--wait", "api")


def s03_inject() -> None:
    toxiproxy("POST", "/proxies/postgres/toxics", {
        "name": S03_TOXIC, "type": "latency", "stream": "downstream",
        "toxicity": 1.0, "attributes": {"latency": 1500, "jitter": 0},
    })


def s03_reset() -> None:
    toxiproxy("DELETE", f"/proxies/postgres/toxics/{S03_TOXIC}")


TERMINATE_APP_CONNECTIONS = """
SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
WHERE usename = 'shopfloor' AND pid <> pg_backend_pid()
  AND backend_type = 'client backend';
"""


def s04_inject() -> None:
    # A new random password that is never printed or saved: the point is
    # that nobody told the app about it.
    new_password = secrets.token_urlsafe(24)
    psql("ALTER USER shopfloor PASSWORD :'pw';", new_password)
    # Drop the pool's already-logged-in connections, as a DB restart would.
    dropped = psql(TERMINATE_APP_CONNECTIONS)
    say(f"password changed in Postgres; dropped {dropped} app connections")


def s04_reset() -> None:
    psql("ALTER USER shopfloor PASSWORD :'pw';", env_file_value("POSTGRES_PASSWORD"))
    say("password set back to POSTGRES_PASSWORD from shopfloor/.env "
        "(the pools reconnect on their own)")


def s05_inject() -> None:
    # Compose checks the image before touching the old container, so remove
    # the old api first: this is the "old version already gone" deploy.
    compose("stop", "api")
    compose("rm", "-f", "api")
    result = compose("up", "-d", "--no-deps", "--no-build", "--pull", "never", "api",
                     env={"SERVICE_VERSION": S05_BAD_TAG}, check=False)
    if result.returncode != 0:
        say(f"deploy failed as intended:\n  {result.stderr.strip()}")


def s05_reset() -> None:
    compose("up", "-d", "--no-deps", "--no-build", "--wait", "api")


SCENARIOS = {
    "S01": (s01_inject, s01_reset),
    "S02": (s02_inject, s02_reset),
    "S03": (s03_inject, s03_reset),
    "S04": (s04_inject, s04_reset),
    "S05": (s05_inject, s05_reset),
}


# --- status -----------------------------------------------------------------

def container_env(service: str) -> dict[str, str]:
    ids = run([*COMPOSE, "ps", "-q", service], check=False, quiet=True).stdout.split()
    if not ids:
        return {}
    out = run(["docker", "inspect", "--format",
               "{{json .Config.Env}}|{{.Config.Image}}", ids[0]],
              check=False, quiet=True).stdout
    env_json, _, image = out.strip().partition("|")
    env = dict(item.split("=", 1) for item in json.loads(env_json or "[]"))
    env["_image"] = image
    return env


def status() -> None:
    if DRY_RUN:
        sys.exit("status only reads; run it without --dry-run")
    api, worker = container_env("api"), container_env("worker")
    toxics = toxiproxy("GET", "/proxies/postgres/toxics", quiet=True) or []
    scan = run(["docker", "ps", "-q", "--filter", f"name={SCAN_CONTAINER}"],
               check=False, quiet=True).stdout.strip()
    # Log in with the password the app has (shopfloor/.env). Use the host name
    # "postgres", not localhost: the postgres image trusts localhost without
    # checking any password, which would hide S04.
    login = run([*COMPOSE, "exec", "-T", "postgres", "psql", "-qAt", "-c", "select 1",
                 f"postgresql://shopfloor:{env_file_value('POSTGRES_PASSWORD')}"
                 "@postgres/shopfloor"], check=False, quiet=True)
    batch = worker.get("WORKER_BATCH_SIZE", "?")
    rows = [
        ("S01", bool(worker) and not batch.isdigit(),
         f"worker WORKER_BATCH_SIZE={batch}"),
        ("S02", api.get("CACHE_MAX_ITEMS") == "0" or bool(scan),
         f"api CACHE_MAX_ITEMS={api.get('CACHE_MAX_ITEMS', '?')}, "
         f"scan load {'running' if scan else 'stopped'}"),
        ("S03", any(t.get("name") == S03_TOXIC for t in toxics),
         f"postgres toxics: {[t.get('name') for t in toxics] or 'none'}"),
        ("S04", login.returncode != 0,
         "app password " + ("REJECTED by Postgres" if login.returncode else "accepted")),
        ("S05", not api, f"api container: {api.get('_image', 'NOT RUNNING')}"),
    ]
    for sid, active, detail in rows:
        print(f"{sid}  {'INJECTED' if active else 'ok      '}  {detail}")


# --- cli --------------------------------------------------------------------

def main() -> None:
    global DRY_RUN
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["inject", "reset", "status"])
    parser.add_argument("scenario", nargs="?", help="S01..S05, or 'all' for reset")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    DRY_RUN = args.dry_run
    preflight()

    if args.action == "status":
        status()
        return
    sid = (args.scenario or "").upper()
    if args.action == "reset" and sid == "ALL":
        # Fix the data path (toxics, password) before recreating containers,
        # so recreated services come up healthy.
        for name in ("S03", "S04", "S02", "S01", "S05"):
            print(f"--- reset {name}")
            SCENARIOS[name][1]()
        if DRY_RUN:
            print("dry run: nothing was changed")
        return
    if sid not in SCENARIOS:
        parser.error(f"scenario must be one of {', '.join(SCENARIOS)}"
                     + (" or all" if args.action == "reset" else ""))
    inject, reset = SCENARIOS[sid]
    (inject if args.action == "inject" else reset)()
    if DRY_RUN:
        print("dry run: nothing was changed")
        return
    done = "injected" if args.action == "inject" else "reset"
    print(f"{sid} {done}. Spec in docs/scenarios/. "
          "Check with `make fault-status`, watch alerts with `make obs-alerts`.")


if __name__ == "__main__":
    main()
