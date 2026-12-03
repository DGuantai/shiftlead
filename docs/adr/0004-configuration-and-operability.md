# ADR-0004 — Configuration and operability baseline

- **Status:** Accepted
- **Date:** 2026-12-03
- **Deciders:** repo owner

## Context

Shopfloor has two long-running services (api, worker) and one job (migrate). Each is configured
only through environment variables (ADR-0001). We need a baseline for how they are configured,
how they report what they are doing, and how an orchestrator decides whether they are healthy,
before there is any dedicated observability stack. The baseline must be good enough to run on
call with today, and must not paint us into a corner when a platform team later adopts
OpenTelemetry.

Failure modes we design against:

- a typo in configuration that the service silently tolerates (falls back to a default, parses
  `"abc"` as 0) and misbehaves for days;
- logs that can only be grepped, not queried, and whose wording changes from release to release,
  breaking every saved search;
- a health check that restarts healthy processes because a dependency blipped;
- an unbounded in-process cache growing until the container is OOM-killed.

## Decision drivers

1. Misconfiguration is loud and immediate.
2. Every important thing a service does is a queryable log event with a stable name.
3. Metrics can be collected without the service knowing where they go.
4. Liveness and readiness mean different things and are never confused.
5. Deferring tracing is a conscious decision with a known cost.

## Options considered

| Concern | Option | For | Against |
|---|---|---|---|
| Logs | Plain text | Human-readable in a terminal | Unqueryable without regexes; fields drift; multi-line traces break collectors |
| Logs | **Structured JSON, stable dotted `event` names** | Queryable by field; `event` is a contract for dashboards and alerts; any collector ingests it | Less readable raw (pipe through `jq`) |
| Metrics | Push (StatsD) | Works for short-lived jobs; no scraping infra | Needs an agent/aggregator; UDP loss; histograms are client-aggregated and lossy |
| Metrics | **Pull (Prometheus `/metrics`)** | De facto standard; the service just exposes state; Azure Monitor and OTel collectors both scrape it | Multi-replica services need per-replica scraping; one-shot jobs need care |
| Tracing | Adopt OpenTelemetry now | Cross-service, cross-queue causality from day one | SDK, collector and backend before we have a second consumer; tempting to over-instrument; not this team's call to make alone |
| Tracing | **Defer, correlate by `order_id` and an incoming `trace_id`** | Zero new infrastructure; `order_id` is on every relevant log line | Cross-service debugging is manual; propagating context through Redis later needs code changes |

## Decision

### Configuration: fail fast

- Each service declares its settings as a `pydantic-settings` model. Types and bounds are
  validated at startup (for example `WORKER_BATCH_SIZE` must be an integer in 1–1000).
- **An invalid configuration logs exactly one line with `event=config.invalid`** (field names and
  messages, never values, since URLs contain credentials) **and exits with status 78**
  (`EX_CONFIG`). With `restart: unless-stopped` this becomes a visible restart loop.
- Settings: `DATABASE_URL`, `REDIS_URL`, `DB_POOL_MIN`, `DB_POOL_MAX`, `WORKER_BATCH_SIZE`,
  `WORK_TIME_MS`, `RECLAIM_IDLE_MS`, `MAX_DELIVERIES`, `STREAM_MAXLEN`, `CACHE_MAX_ITEMS`,
  `LOG_LEVEL`, `SERVICE_VERSION`, `ENVIRONMENT`. Defaults and bounds are in
  `shopfloor/README.md`.

### Logs: structured JSON

- One JSON object per line on stdout with `ts`, `level`, `service`, `version`, `event`, `msg`,
  plus `order_id`, `trace_id` and `error` where relevant.
- `event` is a **stable, dotted name** (`order.created`, `order.processed`,
  `db.pool.timeout`, …). Renaming an event is a breaking change to the log contract and needs a
  note in the changelog. Third-party library logs are wrapped with `event=log.unstructured`.

### Metrics: Prometheus pull

- api serves `/metrics` on its HTTP port (8000); worker serves `/metrics` on a small HTTP
  server on port 9100. Names follow Prometheus conventions (`_total`, `_seconds`).

### Health: liveness is not readiness

- `GET /healthz` (**liveness**) returns 200 whenever the process can serve HTTP. It checks no
  dependencies.
- `GET /readyz` (**readiness**, api only) returns 200 only if Postgres (`SELECT 1` through the
  pool) and Redis (`PING`) both answer within **500 ms**; otherwise 503 with the failing checks
  and a `dependency.unreachable` log line.
- **Readiness must never be used as liveness.** If a Postgres blip failed liveness, the
  orchestrator would restart every replica at once; they would come back to the same blip, and a
  short dependency outage would become a restart storm plus cold caches and reconnect floods.
  Readiness only takes a replica out of load balancing; it recovers on its own.
- Note: readiness also fails when the local pool cannot hand out a connection within 500 ms. That
  is intended: an exhausted replica should shed traffic.

### Tracing: deferred

- No distributed tracing. Requests and messages are correlated by `order_id`, which is on every
  order-related log line in both services.
- If an incoming request has a W3C `traceparent` header, the api parses its `trace_id`, logs it,
  and **copies the `traceparent` into the stream entry**; the worker logs the same `trace_id`.
  This is the cheapest step that keeps the async hop joinable later.
- **Cost of deferring:** cross-service debugging relies on `order_id` and log search; there are
  no spans, so "where did the time go" inside a request is answered only by histograms. Proper
  propagation through Redis later requires code changes in both services (inject on `XADD`,
  extract on read), which we have kept small by already carrying `traceparent`.

### Product cache bound: an accepted risk

- `GET /products` and `GET /products/{sku}` are served through an in-process LRU cache with a
  60 s TTL, bounded by `CACHE_MAX_ITEMS` (default 1000). **`CACHE_MAX_ITEMS=0` means
  unbounded.** Lookups for unknown SKUs are cached too (negative caching), so with `0` the cache
  grows with every distinct SKU requested, and expired entries are only dropped when that key is
  read again.
- We accept this as an **operational risk owned by config review**: `0` exists for debugging and
  benchmarking, and must not reach a shared environment. The `product_cache_items` gauge shows
  growth; the api's `mem_limit` (256 MB) bounds the damage to an OOM restart.

## Consequences

### Positive

- Bad config shows up as a restart loop with one clear log line, not as subtle misbehaviour.
- Logs and metrics are contracts that the observability layer can build on without app changes.
- Orchestrators get correct liveness and readiness semantics.

### Negative, with mitigations

| Consequence | Mitigation |
|---|---|
| Fail-fast can take a whole service down on a bad deploy | That is the point: it is visible and fast to roll back (runbook "deploy rollback"); a silent misbehaviour is worse |
| JSON logs are hard to read raw | Runbooks give `jq` filters for the common questions (by `event`, by `order_id`, non-info only). `make logs` stays raw: Postgres and Redis lines are not JSON, and a filter that breaks on them is worse than none |
| Without tracing, causality across api → Redis → worker is reconstructed by hand | `order_id` everywhere; `traceparent` carried in stream entries; revisit trigger below |
| Two worker replicas both export queue gauges | Queue gauges describe shared state; aggregate with `max` not `sum` (README) |
| `CACHE_MAX_ITEMS=0` can grow memory without bound | Default 1000; `product_cache_items` gauge; `mem_limit`; config review owns the risk |

## Revisit when

- A platform or observability team adopts OpenTelemetry (replace the hand-rolled `trace_id`
  handling with the SDK and propagate through the stream).
- Log volume or cost makes per-request logging a problem.
- The product cache is shared across replicas or needs invalidation on writes.

## Validation

- [ ] Invalid settings (`WORKER_BATCH_SIZE=abc`) produce exactly one `config.invalid` line and
      exit status 78. *Unit test `test_invalid_settings_exit_78`; manual restart-loop check in
      README.*
- [ ] Settings parse types and bounds correctly. *Unit tests in `test_config.py`.*
- [ ] Log lines are JSON with the required keys. *Unit test `test_json_log_shape`.*
- [ ] `trace_id` is parsed from a valid `traceparent` and ignored when malformed.
      *Unit tests `test_traceparent_*`.*
- [ ] `/healthz` does not touch dependencies; `/readyz` fails when Postgres is cut.
      *Integration test `test_readyz_fails_when_postgres_cut`.*
- [ ] api and worker expose every metric listed in the README. *Integration tests
      `test_api_metrics_exposed`, `test_worker_metrics_exposed`.*
- [ ] Cache respects `CACHE_MAX_ITEMS`, and `0` is unbounded. *Unit tests in `test_cache.py`.*
