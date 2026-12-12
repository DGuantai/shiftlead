# CLAUDE.md

**Shiftlead**: an AI platform that investigates incidents and ships fixes, wrapped around an existing non-AI app.

- `shopfloor/`: the brownfield app (FastAPI api, Redis Streams worker, Postgres). Built in Week 1. Details: `shopfloor/README.md`.
- `docs/adr/`: architecture decisions. `docs/runbooks/`: ops runbooks. Read these when a task touches them.
- Platform folders (`shiftlead/`, `evals/`, `observability/`, `faults/`, `infra/`) get created as the weeks go.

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
