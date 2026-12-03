# One-shot build: Shopfloor (the target app for Shiftlead), from an empty repo

> **Usage:** create an empty folder in WSL, put only this file in it, start Claude Code there and say:
> "Read SHOPFLOOR_BUILD_PROMPT.md and execute it end to end, phase by phase. Don't stop for plan reviews; this is a one-shot build. Work through the acceptance checklist and fix anything that fails before you finish."

---

## Your task

Starting from an empty directory, create **Shopfloor**, an order-processing service, together with its engineering history: repo conventions, architecture decision records (ADRs), code, tests, CI, runbooks.

Shopfloor stands in for an **existing company's production app**. An AI agent platform will later be wrapped around it by an outside team. Make it look like the work of a competent, ordinary engineering team: clean, tested, sensibly operated, **not AI-native**. No AI features, no OpenTelemetry, no Grafana.

Work in the phases below, in order. **The ADRs are written before any code, and the code must conform to them.** If you find an ADR is wrong while building, fix the ADR first (and say so in the commit message), then the code.

---

## Phase 0 — Bootstrap

1. `git init -b main`
2. Create `.gitignore` (Python, uv, `.env`, `.venv`, `__pycache__`, `.mypy_cache`, `.ruff_cache`, `.pytest_cache`, editor files)
3. If `CLAUDE.md` does not exist, create it with **exactly** this content. If it exists, check it matches; if it differs, keep the existing file and mention the differences in your final report:

~~~markdown
# CLAUDE.md — shiftlead

## What this repo is
**Shiftlead** is an AI shift lead for brownfield systems: an agent platform that investigates incidents, proposes fixes and ships changes with evals and approvals. It is wrapped around an existing, non-AI-native application. It is a learning-and-portfolio project with founder ambitions.
- `shopfloor/` is the **brownfield app**. It stands in for a company's existing production system. It was built in one pass from `SHOPFLOOR_BUILD_PROMPT.md`.
- Everything else (`shiftlead/`, `observability/`, `faults/`, `evals/`, `infra/`) is **Shiftlead**, the AI platform that gets adopted around it. This is where the real work and learning happen.

The owner is an experienced DevOps engineer moving into senior AI engineering / AI platform engineering. The goal is deep, defensible understanding of agent orchestration, evals and observability.

## Brownfield rule
After the initial build, treat `shopfloor/` like another team's code:
- The platform must work **around** it: config, env vars, Toxiproxy, zero-code instrumentation, sidecars, wrappers.
- Changes to `shopfloor/` happen only through small, justified PRs, as an outside platform team would make them. Call out any such change explicitly.
- Never add AI or agent code inside `shopfloor/`.

## How to work with me on the platform
- Before writing more than ~100 lines in `shiftlead/`, `evals/` or `observability/`, give a short plan (files, approach, trade-offs) and wait for my go.
- I own the contracts: ADRs, scenario specs, eval rubrics, policies. If code needs a contract change, stop and propose it.
- Explain non-obvious decisions in commit messages.
- Ask before adding a dependency.
- Never write secrets to files: `.env` (gitignored) locally, Key Vault / managed identity in Azure.
- **Agents must never be able to edit the tests, scenarios, evals or policies that grade or constrain them.**

## Stack and constraints
- Python 3.12, `uv`, FastAPI, psycopg 3, redis-py, pytest, ruff, mypy (strict on new code)
- **Docker Compose locally. No Kubernetes.** Azure for cloud: Container Apps, PostgreSQL Flexible Server, Key Vault, managed identities, Azure Monitor
- Terraform (azurerm); GitHub Actions with OIDC to Azure, no stored secrets
- Agents: LangGraph + Claude models (tiered); MCP for tools; Langfuse + OpenTelemetry for agent tracing

## Layout
- `shopfloor/`: brownfield app (api, worker, common, migrations, loadtest, compose.yaml)
- `observability/`: OTel collector, Grafana LGTM, dashboards and alerts as code
- `faults/`: fault injector driven by `docs/scenarios/*.yaml`
- `shiftlead/`: agents, MCP servers, model gateway, policy gate
- `evals/`: eval harness, datasets, graders, reports
- `infra/terraform/`: Azure
- `docs/`: ADRs, scenarios, runbooks, assessments

## Commands
- `make up` / `make down` / `make load` / `make spike`
- `make test` / `make test-integration` / `make lint` / `make typecheck`
- Later: `make inject S=S01` / `make verify S=S01` / `make reset` / `make eval`
~~~

4. Create `docs/adr/0000-template.md` with this structure, which every ADR follows:
   `Title` · `Status` · `Date` · `Context` · `Decision drivers` · `Options considered` (a table, at least 3 options with for/against) · `Decision` · `Consequences` (positive; negative with mitigations, as a table) · `Revisit when` · `Validation` (concrete, testable checks)
5. Commit: `chore: bootstrap repo conventions and ADR template`

---

## Phase 1 — Architecture decision records

Write these five ADRs in `docs/adr/`, status **Accepted**, dated today. Each must be specific and argued like a senior engineer wrote it: real trade-offs, named failure modes, testable validation. No filler. The briefs below are the decisions and the points each ADR **must** cover. Expand them into full ADRs using the template.

### ADR-0001 — Monorepo, local-first development and evaluation
- **Context:** five linked areas (shopfloor, observability, faults, shiftlead (the agent platform), infra) coupled through *contracts*, not imports: scenario specs are read by the fault injector *and* the eval harness; telemetry is produced by shopfloor and consumed by an observability tool layer; a future change agent edits shopfloor and is validated by the same CI. One developer. Evals will run every scenario many times, so runs must be cheap, fast, resettable.
- **Options:** monorepo / polyrepo / hybrid; and local Compose first vs Azure from day one.
- **Decision:** single monorepo with top-level boundaries. Docker Compose is the primary environment for dev, fault injection and evals; Azure (Container Apps) is a later deployment target.
- **Must cover:** path-filtered CI; same images locally and in cloud; 12-factor config; parity gaps (revisions, managed identity, Azure Monitor) and their mitigations; **the rule that an agent must never be able to edit the tests, scenarios, evals or policies that grade it** (CODEOWNERS + a CI check that blocks agent-authored PRs outside an allowlist).
- **Revisit:** when the platform must operate on other repos; when parity bugs cost more than they save.

### ADR-0002 — Redis Streams for the API → worker handoff
- **Context:** `POST /orders` returns 202; fulfilment is async. Needs at-least-once delivery, consumer groups, introspection (lag, pending, idle time), reclaim of messages from dead consumers, poison-message isolation, trace-context carriage, local-first.
- **Options:** Redis Streams / Redis lists (`BRPOP`, or the `BLMOVE` reliable-queue pattern) / Azure Service Bus / Postgres queue with `SELECT … FOR UPDATE SKIP LOCKED`. Explain why the Postgres queue is the strongest alternative (transactional enqueue, no dual write) and why it's rejected (we want a separate broker with its own failure surface, and first-class pending-entry signals).
- **Decision:** stream `orders`, consumer group `fulfilment`.
- **Must cover:** worker idempotency (`UPDATE … WHERE status IN ('pending','processing')`); `XACK` only **after** DB commit, and why; `XAUTOCLAIM` after `RECLAIM_IDLE_MS`; DLQ stream `orders.dlq` after `MAX_DELIVERIES`; `MAXLEN ~` trimming **can drop un-acked entries**, so size it far above the worst backlog; Redis `appendonly yes`; `traceparent` field carried in each entry; queue metrics.
- **Known flaw, accepted explicitly:** the **dual write** (insert into Postgres, then `XADD`). If `XADD` fails, the order is stuck `pending`. Accepted because it's observable (`orders_pending_oldest_seconds`) and is a realistic bug class; fix path is a transactional outbox + relay, or the Postgres queue.
- **Revisit:** at the Azure move (container-app Redis vs Azure Managed Redis vs Service Bus); if stuck-pending orders show up outside tests.

### ADR-0003 — PostgreSQL, explicit SQL, and forward-only migrations
- **Decision:** Postgres 16 (`pgvector/pgvector:pg16` image, so the extension is available later without changing images); psycopg 3 with explicit SQL, no ORM; `psycopg_pool` sized by `DB_POOL_MIN`/`DB_POOL_MAX`; plain-SQL forward-only migrations `NNNN_name.sql`, applied by a **one-shot `migrate` service** that records versions in `schema_migrations` and takes a Postgres **advisory lock** so concurrent runs are safe.
- **Options:** SQLAlchemy ORM + Alembic / Alembic without ORM / migrations at app startup / one-shot migrate service.
- **Must cover:** why not migrate on app startup (races between replicas, crash loops that hide the real error); a failing migration blocks api and worker startup *by design*; pool exhaustion as a named failure mode (timeouts, `db.pool.timeout` event, pool metrics); rollback strategy for forward-only migrations (expand/contract).
- **Revisit:** schema complexity growing enough to justify an ORM or Alembic.

### ADR-0004 — Configuration and operability baseline
- **Decision:**
  - pydantic-settings with **fail-fast validation**: an invalid config logs one `event=config.invalid` line and exits non-zero
  - structured JSON logs with stable dotted `event` names
  - Prometheus pull metrics on `/metrics`
  - `/healthz` (liveness: process up) vs `/readyz` (readiness: dependencies reachable within 500 ms)
  - **no distributed tracing for now**; correlate by `order_id`, plus `trace_id` parsed from an incoming `traceparent` if present
- **Options:** for logs, plain text vs JSON; for metrics, push (StatsD) vs pull (Prometheus); for tracing, adopt OpenTelemetry now vs defer.
- **Must cover:**
  - fail-fast turns a bad deploy into a visible restart loop rather than silent misbehaviour
  - why readiness must not be used for liveness (restart storms when a dependency blips)
  - the cost of deferring tracing: cross-service debugging relies on `order_id`, and the async hop through Redis would need code changes to propagate context later
  - the product cache bound `CACHE_MAX_ITEMS`, where `0` means unbounded. Record it as an accepted operational risk, owned by config review.
- **Revisit:** when a platform/observability team adopts OpenTelemetry.

### ADR-0005 — Toxiproxy in the local data path for resilience testing
- **Decision:** in Compose, api and worker reach Postgres and Redis **only through Toxiproxy** proxies, configured at startup from a JSON file. Faults (latency, resets, bandwidth limits, timeouts) are injectable at runtime with no code changes.
- **Options:** no fault tooling / Toxiproxy / `tc netem` on containers / app-level fault flags.
- **Must cover:** why app-level fault flags are rejected (they pollute production code and test a different path); the small latency overhead; only in non-production environments; this enables repeatable resilience and incident drills.
- **Revisit:** when moving to Azure (Azure Chaos Studio or equivalent).

Commit: `docs: ADR-0001..0005 architecture decisions`

---

## Phase 2 — Build Shopfloor

All code lives under `shopfloor/`, except the root `Makefile` and `.github/workflows/`.

### Stack
Python 3.12, `uv` workspace with packages `common`, `api`, `worker`; FastAPI + uvicorn; psycopg 3 + `psycopg_pool`; redis-py (asyncio); pydantic-settings; prometheus-client; pytest; ruff; mypy (strict). Postgres 16 (`pgvector/pgvector:pg16`), Redis 7, Toxiproxy, k6.

### Data (per ADR-0003)
- `products(id, sku unique, name, price_cents, active, updated_at)`, seeded with ~50 products
- `orders(id uuid pk, customer_id, items jsonb, total_cents, status ['pending','processing','done','failed'], attempts int, created_at, updated_at)`, with an index on `(status, created_at)`

### API (`shopfloor/api`)
- `POST /orders`: validate items against active products, compute the total, insert a `pending` order, `XADD` to `orders` (`order_id`, `enqueued_at`, `traceparent` if the request had one). Returns 202 with the id. Keep the dual write (ADR-0002); no outbox.
- `GET /orders/{id}`, `GET /orders?status=&limit=`
- `GET /products`, `GET /products/{sku}`, through the in-process cache bounded by `CACHE_MAX_ITEMS` (ADR-0004). Don't add warnings about `0`.
- `GET /healthz`, `GET /readyz`, `GET /metrics`

### Worker (`shopfloor/worker`)
Implement ADR-0002 exactly:
- consumer group reads in batches of `WORKER_BATCH_SIZE`
- per message: `processing` → simulated work (`WORK_TIME_MS` ±20% jitter) → idempotent `done` → `XACK` after commit
- `XAUTOCLAIM`; DLQ after `MAX_DELIVERIES` (mark the order `failed`); `MAXLEN ~ STREAM_MAXLEN`
- graceful SIGTERM shutdown
- small HTTP port for `/metrics` and `/healthz`

### Configuration (per ADR-0004)
Env vars: `DATABASE_URL, REDIS_URL, DB_POOL_MIN, DB_POOL_MAX, WORKER_BATCH_SIZE, WORK_TIME_MS, RECLAIM_IDLE_MS, MAX_DELIVERIES, STREAM_MAXLEN, CACHE_MAX_ITEMS, LOG_LEVEL, SERVICE_VERSION, ENVIRONMENT`. Provide `.env.example`.

### Logs and metrics (per ADR-0004)
- **Logs**: JSON with `ts, level, service, version, event, msg`, plus `order_id`, `trace_id`, `error` where relevant. Events include `order.created`, `order.enqueued`, `order.processed`, `order.redelivered`, `order.dead_lettered`, `db.pool.timeout`, `config.invalid`, `dependency.unreachable`.
- **api metrics**: request count and latency histogram by route and status, `product_cache_items`, DB pool in-use/size
- **worker metrics**: processed, failed, redelivered and dead-lettered totals; processing duration histogram; `queue_lag`, `queue_pending`, `queue_oldest_pending_seconds`, `queue_dlq_length`; `orders_pending_oldest_seconds` from Postgres, refreshed every 15s

### Docker Compose (`shopfloor/compose.yaml`, per ADR-0001/0005)
- Services: `postgres`, `redis` (`appendonly yes`), `toxiproxy` (+ config JSON), `migrate` (one-shot, must succeed before api/worker start), `api`, `worker` (2 replicas)
- api and worker connect **only via Toxiproxy**
- Healthchecks everywhere; `restart: unless-stopped` on api/worker; `mem_limit` api 256m, worker 192m
- Multi-stage Dockerfiles, non-root user, images tagged from `SERVICE_VERSION`; named volumes

### Runbooks (`docs/runbooks/`)
Six short runbooks written like a real team's: useful, a bit uneven, **one slightly out of date** (e.g. references a metric or command that has since changed). Topics: API 5xx spike, worker not consuming, DB connection exhaustion, Redis down, deploy rollback, stuck pending orders.

### Tests
- **Unit**: validation, totals, config parsing, idempotent update, DLQ decision
- **Integration** (`make test-integration`, against Compose): an order reaches `done`; a worker killed mid-message causes no loss or double completion; a malformed entry lands in `orders.dlq`; `/readyz` fails when Postgres is cut via Toxiproxy
- **Load**: `shopfloor/loadtest/steady.js` (~20 rps), `spike.js`

### Makefile (root)
`up, down, logs, ps, migrate, load, spike, test, test-integration, lint, typecheck, fmt, build`

### CI (`.github/workflows/shopfloor-ci.yml`)
Path-filtered to `shopfloor/**`: ruff, mypy, unit tests, integration tests (Compose on the runner), image build, uv cache.

### README (`shopfloor/README.md`)
Purpose, architecture diagram (Mermaid), how to run, config reference, metrics and log-event reference, links to the ADRs, and known limitations (dual write, no tracing, unbounded cache setting).

### Out of scope
OpenTelemetry, a Grafana/Loki/Tempo/Prometheus server, alert rules, the fault injector, Terraform, any AI or agent code.

Commit in logical steps (for example: data layer + migrations; api; worker; compose + Toxiproxy; tests; CI; runbooks + README), each with a message explaining the why.

---

## Phase 3 — Acceptance checklist
Verify each item yourself. Fix failures before finishing.
1. `make up` → all healthy; `make migrate` is idempotent
2. `make load` for 2 min → orders reach `done`; p95 `POST /orders` < 200 ms locally
3. Kill a worker mid-load and restart it → no lost or double-completed orders
4. A malformed stream entry → in `orders.dlq` after `MAX_DELIVERIES`
5. `WORKER_BATCH_SIZE=abc` → worker logs `config.invalid` and restart-loops
6. Toxiproxy latency on Postgres → API latency rises; `/readyz` reports correctly
7. `make lint typecheck test test-integration` all green
8. `/metrics` on api and worker exposes every metric listed above
9. Every ADR's *Validation* section is either covered by a test or listed in the README as a manual check
10. Code matches the ADRs. List any deviations and how you resolved them.

## Phase 4 — Report
Finish with a short report: what was built, the commit list, acceptance results, any ADR changes made during the build, and known gaps.