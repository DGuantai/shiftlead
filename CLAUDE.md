# CLAUDE.md

**Shiftlead**: an AI platform that investigates incidents and ships fixes, wrapped around an existing non-AI app.

- `shopfloor/`: the brownfield app (FastAPI api, Redis Streams worker, Postgres). Built in Week 1. Details: `shopfloor/README.md`.
- `docs/adr/`: architecture decisions. `docs/runbooks/`: ops runbooks. Read these when a task touches them.
- `docs/scenarios/`: fault scenarios S01-S05 (answer keys for evals). Read-only for agents.
- `observability/`: local Prometheus, Alertmanager, Grafana, webhook stub; alert rules in `observability/prometheus/alerts.yml`.
- `faults/`: fault injector for the scenarios. `infra/`: Terraform for Azure (dev is torn down).
- `shiftlead/`: the AI platform (Investigator agent, MCP tool servers). Its own uv project, separate from `shopfloor/`. Settings in `shiftlead/.env` (see `.env.example`).
- Platform folder still to come: `evals/`.

## Rules
- Treat `shopfloor/` as another team's code. Work around it (config, env vars, Toxiproxy, sidecars). Change it only in small, justified PRs and say so. No AI code inside it.
- Before writing more than ~100 lines of platform code, give a short plan and wait for a go.
- I own ADRs, scenarios, eval rubrics and policies. Propose changes; don't just make them.
- Ask before adding a dependency. No secrets in files (`.env` is gitignored).
- Agents must never be able to edit the tests, evals or policies that grade them.

## Stack
Python 3.12, uv, FastAPI, psycopg 3, redis-py, pytest, ruff, mypy --strict. Docker Compose locally (no Kubernetes).

## Commands (run from repo root)
- `make up` / `make down` / `make logs S=api`
- `make test` (unit) / `make test-integration` (needs `make up`)
- `make lint` / `make typecheck` / `make fmt`
- `make load` / `make spike`
- `make obs-up` / `make obs-down` / `make obs-test` (alert rule tests) / `make obs-alerts` / `make obs-reload`
- `make fault-inject S=S03` / `make fault-reset S=S03` (or `S=all`) / `make fault-status`
- `make sl-sync` / `make sl-test` / `make sl-lint` / `make sl-typecheck` / `make sl-fmt` / `make sl-config` (Shiftlead)
- `make sl-smoke-docker` (needs `make up`) / `make sl-smoke-obs` (needs `make obs-up`): call every tool of one MCP server once. Both servers are registered for Claude Code in `.mcp.json` (`shiftlead-docker`, `shiftlead-obs`).
