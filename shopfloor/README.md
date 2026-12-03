# Shopfloor

Shopfloor is the order-processing service: it accepts orders over HTTP, validates them against
the product catalogue, and fulfils them asynchronously in a pool of workers. It is a small,
conventional Python service: FastAPI, Postgres, Redis Streams, Prometheus metrics, JSON logs.

Decisions behind it are in the ADRs:

| ADR | Decision |
|---|---|
| [0001](../docs/adr/0001-monorepo-local-first.md) | Monorepo, Docker Compose first, Azure later |
| [0002](../docs/adr/0002-redis-streams-handoff.md) | Redis Streams between api and worker; ack after commit; DLQ |
| [0003](../docs/adr/0003-postgres-explicit-sql-migrations.md) | Postgres 16, explicit SQL, forward-only migrations via a one-shot job |
| [0004](../docs/adr/0004-configuration-and-operability.md) | Fail-fast config, JSON logs, Prometheus, liveness vs readiness, no tracing yet |
| [0005](../docs/adr/0005-toxiproxy-data-path.md) | Toxiproxy between the services and their data stores (local/CI only) |

Runbooks: [docs/runbooks](../docs/runbooks/README.md).

## Architecture

```mermaid
flowchart LR
    client([client]) -->|HTTP :8000| api
    subgraph compose[Docker Compose]
        api[api<br/>FastAPI]
        worker[worker x2]
        tp[[toxiproxy<br/>:8474 API]]
        pg[(postgres 16)]
        rd[(redis 7<br/>appendonly)]
        migrate[/migrate<br/>one-shot/]
    end
    api -->|:15432| tp
    api -->|:16379 XADD orders| tp
    worker -->|:15432| tp
    worker -->|:16379 XREADGROUP / XACK| tp
    tp --> pg
    tp --> rd
    migrate --> pg
```

1. `POST /orders` prices the items against active products, inserts the order as `pending`,
   commits, then `XADD`s `{order_id, enqueued_at, traceparent?}` to the `orders` stream and
   returns `202`.
2. Workers in consumer group `fulfilment` read batches, mark each order `processing`, do the
   (simulated) work, mark it `done`, commit, and only then `XACK`.
3. Entries left un-acked by a dead worker are reclaimed after `RECLAIM_IDLE_MS`; entries that
   fail `MAX_DELIVERIES` times go to `orders.dlq` and their order is marked `failed`.

## Running it

Prerequisites: Docker with Compose v2, [uv](https://docs.astral.sh/uv/), GNU make. All commands
run from the **repo root**.

```bash
make up                 # builds images, creates shopfloor/.env from .env.example, waits for healthy
make ps                 # status
make logs S=worker      # follow one service's logs (JSON; pipe through jq)
make migrate            # re-run migrations (idempotent)
make load               # k6: ~20 rps for 2 minutes, p95 thresholds
make spike              # k6: 20 -> 200 rps -> 20
make down               # stop (volumes kept); add -v by hand to wipe data
```

Try it:

```bash
curl -s localhost:8000/products | jq '.[0]'
curl -s -XPOST localhost:8000/orders -H 'content-type: application/json' \
  -d '{"customer_id":"c-1","items":[{"sku":"FST-M8-40","quantity":2}]}'
curl -s localhost:8000/orders/<id> | jq .status
```

Development:

```bash
make lint typecheck test   # ruff, mypy --strict, unit tests (no Docker needed)
make test-integration      # against the running stack (make up first), ~2 minutes
make fmt                   # format and autofix
```

### Ports (bound to 127.0.0.1)

| Port | What |
|---|---|
| 8000 | api |
| 9101, 9102 | worker replicas' `/metrics` and `/healthz` |
| 8474 | Toxiproxy API |
| 55432 | Postgres, direct (for tests and psql; services go through Toxiproxy) |
| 56379 | Redis, direct (same) |

### Injecting faults

```bash
# 300 ms latency on every Postgres response
curl -s -XPOST localhost:8474/proxies/postgres/toxics \
  -d '{"name":"slow","type":"latency","attributes":{"latency":300}}'
# cut Redis entirely
curl -s -XPOST localhost:8474/proxies/redis -d '{"enabled":false}'
# undo everything
curl -s -XPOST localhost:8474/reset
```

## Configuration

Environment variables only, validated at startup. Anything invalid logs one `config.invalid`
line and exits with status 78. In Compose, values come from `shopfloor/.env`
(see `.env.example`). `DATABASE_URL` and `REDIS_URL` are assembled in `compose.yaml`.

| Variable | Used by | Default | Bounds / meaning |
|---|---|---|---|
| `DATABASE_URL` | all | required | `postgres://` or `postgresql://` URL |
| `REDIS_URL` | api, worker | required | `redis://` or `rediss://` URL |
| `DB_POOL_MIN` | api, worker | 2 | 1–100, ≤ `DB_POOL_MAX` |
| `DB_POOL_MAX` | api, worker | 10 | 1–200, per process |
| `WORKER_BATCH_SIZE` | worker | 10 | 1–1000 entries per read, processed concurrently |
| `WORK_TIME_MS` | worker | 200 | 0–600000, simulated work per order, ±20% jitter |
| `RECLAIM_IDLE_MS` | worker | 15000 | ≥ 1000; must be well above the slowest legitimate processing time |
| `MAX_DELIVERIES` | worker | 3 | 1–100 deliveries before dead-lettering |
| `STREAM_MAXLEN` | api, worker | 100000 | ≥ 1000; approximate cap on `orders` and `orders.dlq`. **Trimming drops un-acked entries.** |
| `CACHE_MAX_ITEMS` | api | 1000 | ≥ 0; product cache size, `0` = unbounded |
| `LOG_LEVEL` | all | INFO | DEBUG, INFO, WARNING, ERROR (any case) |
| `SERVICE_VERSION` | all | 0.0.0-dev | logged on every line; also tags images in Compose |
| `ENVIRONMENT` | all | local | local, ci, dev, staging, production |

Fixed in code (change by PR): product cache TTL 60 s; pool checkout timeout 5 s; readiness budget
500 ms; worker read block 2 s; reclaim tick 5 s; queue metrics refresh 5 s, Postgres metric 15 s.

## Metrics

api: `GET :8000/metrics`. worker: `GET :9100/metrics` (9101/9102 on the host).

| Metric | Service | Type | Meaning |
|---|---|---|---|
| `http_requests_total{route,method,status}` | api | counter | Requests by route template |
| `http_request_duration_seconds{route,method,status}` | api | histogram | Request latency |
| `product_cache_items` | api | gauge | Entries in the product cache |
| `orders_created_total` | api | counter | Orders stored |
| `orders_enqueue_failed_total` | api | counter | Orders stored but not queued (dual-write failures) |
| `db_pool_size`, `db_pool_max` | both | gauge | Open / maximum pool connections |
| `db_pool_connections_in_use` | both | gauge | Connections checked out |
| `db_pool_requests_waiting` | both | gauge | Callers waiting for a connection |
| `db_pool_timeouts_total` | api | counter | Gave up waiting for a connection (→ 503). Worker timeouts show up as `order.processing_failed` |
| `orders_processed_total` | worker | counter | Orders completed |
| `orders_failed_total` | worker | counter | Processing attempts that raised |
| `orders_redelivered_total` | worker | counter | Entries reclaimed from idle consumers |
| `orders_dead_lettered_total` | worker | counter | Entries moved to `orders.dlq` |
| `order_processing_duration_seconds` | worker | histogram | Pick-up to ack |
| `queue_lag` | worker | gauge | Entries not yet delivered to the group |
| `queue_pending` | worker | gauge | Delivered, not acked |
| `queue_oldest_pending_seconds` | worker | gauge | Age of the oldest un-acked entry |
| `queue_dlq_length` | worker | gauge | Length of `orders.dlq` |
| `orders_pending_oldest_seconds` | worker | gauge | Age of the oldest `pending` order in Postgres |

Queue gauges describe shared state and are exported by every worker replica: aggregate them with
`max`, not `sum`.

## Log events

One JSON object per line: `ts, level, service, version, event, msg`, plus `order_id`, `trace_id`,
`error` and event-specific fields. `event` names are a contract. Don't rename them without a
note here.

| Event | Service | Level | When |
|---|---|---|---|
| `service.started` / `service.stopping` / `service.stopped` | all | info | Lifecycle |
| `config.invalid` | all | error | Settings rejected; process exits 78 |
| `order.created` | api | info | Order committed as `pending` |
| `order.enqueued` | api | info | Stream entry written |
| `order.enqueue_failed` | api | error | Committed but `XADD` failed: order will stay pending |
| `db.pool.timeout` | api | warning | No connection within 5 s; request got 503 |
| `dependency.unreachable` | api, worker | warning/error | Postgres or Redis failed a check or a call |
| `http.unhandled_error` | api | error | Bug; request got 500; includes `stack` |
| `order.processed` | worker | info | Order completed and acked |
| `order.duplicate_skipped` | worker | info | Entry for an already-finished order, acked without work |
| `order.processing_failed` | worker | warning | Attempt raised; entry stays pending for retry |
| `order.redelivered` | worker | warning | Idle entry reclaimed from another consumer |
| `order.dead_lettered` | worker | error | Moved to `orders.dlq` after `MAX_DELIVERIES` |
| `order.dead_letter_failed` | worker | error | Could not dead-letter; retried next reclaim |
| `queue.group_created` | worker | info | Consumer group created |
| `queue.entry_trimmed` | worker | error | A pending entry was trimmed by `MAXLEN` before being acked |
| `metrics.refresh_failed` | worker | warning | Queue gauges could not be refreshed |
| `migration.applied` / `migration.completed` / `migration.failed` | migrate | info/error | Migration job |
| `log.unstructured` | all | any | Third-party library message (has a `logger` field) |

## Validation checks

Every ADR's *Validation* section is covered by an automated test or by one of the manual checks
below.

| Check | How |
|---|---|
| Order reaches `done` (0002) | `test_order_reaches_done` |
| Killed worker loses nothing, completes nothing twice (0002) | `test_killed_worker_loses_nothing` |
| Malformed entry → `orders.dlq` after `MAX_DELIVERIES` (0002) | `test_malformed_entry_dead_lettered`, `test_should_dead_letter` |
| Idempotent done / ack after commit (0002) | `test_mark_done_is_idempotent`, `test_ack_happens_after_commit`, `test_no_ack_when_commit_fails` |
| `traceparent` carried in the stream (0002, 0004) | `test_stream_entry_carries_traceparent`, `test_traceparent_*` |
| Edited migration rejected (0003) | `test_changed_checksum_is_rejected` |
| Pool exhaustion → 503 + `db.pool.timeout` (0003) | `test_pool_timeout_maps_to_503` |
| Config invalid → one line, exit 78 (0004) | `test_invalid_settings_exit_78` |
| JSON log shape (0004) | `test_json_log_shape` |
| `/readyz` fails when Postgres is cut, `/healthz` doesn't (0004, 0005) | `test_readyz_fails_when_postgres_cut` |
| Latency toxic raises API latency (0005) | `test_postgres_latency_raises_api_latency` |
| Every listed metric is exposed (0002, 0004) | `test_api_metrics_exposed`, `test_worker_metrics_exposed` |
| Cache bound, `0` unbounded (0004) | `tests/unit/test_cache.py` |

Manual checks (run before a release, or when touching the relevant area):

- [ ] **Migrations idempotent** (0003): `make migrate` twice; second run logs
      `0 migration(s) applied`. Also a CI step.
- [ ] **api/worker wait for migrate** (0003): `compose.yaml` has
      `depends_on: migrate: condition: service_completed_successfully`; break a migration
      locally and confirm api and worker don't start.
- [ ] **Restart loop on bad config** (0004): `WORKER_BATCH_SIZE=abc docker compose ... up -d worker`;
      `docker compose ps` shows restarts and the logs show `config.invalid`.
- [ ] **Redis persistence** (0002): `docker compose exec redis redis-cli CONFIG GET appendonly`
      → `yes`.
- [ ] **Services only reach data stores through Toxiproxy** (0005): no `postgres:5432` or
      `redis:6379` in the api/worker environment in `compose.yaml`.
- [ ] **Path-filtered CI** (0001): `.github/workflows/shopfloor-ci.yml` has a `paths:` filter.
- [ ] **No cross-area imports** (0001): shopfloor packages depend only on `shopfloor-common`.
- [ ] **Agent guard** (0001): *not yet in place*, see known limitations.

## Known limitations

- **Dual write (ADR-0002).** The order is committed before the `XADD`. If Redis is unavailable
  at that moment the api returns 503, but the order stays `pending` forever and a retrying client
  creates a duplicate. Watch `orders_pending_oldest_seconds` and `orders_enqueue_failed_total`.
  The fix is a transactional outbox.
- **No distributed tracing (ADR-0004).** Correlate by `order_id`. A caller's `traceparent` is
  logged as `trace_id` and carried through the stream, but no spans are produced.
- **`CACHE_MAX_ITEMS=0` is unbounded (ADR-0004).** Unknown SKUs are cached too, so the cache
  grows with every distinct SKU requested until the api hits its 256 MB memory limit.
  Config review owns this risk.
- **Stale pooled connections after a database drop.** The pools don't health-check connections
  on checkout. After Postgres (or the proxy) drops connections, each stale connection fails one
  operation before it's discarded. For the api that is a brief burst of 503s. For the worker
  it is a failed attempt whose entry is retried only after `RECLAIM_IDLE_MS`.
- **`MAXLEN ~` trimming can drop un-acked entries** if the backlog ever approaches
  `STREAM_MAXLEN` (ADR-0002). Logged as `queue.entry_trimmed`.
- **Long dependency outages dead-letter healthy orders.** An outage longer than about
  `MAX_DELIVERIES × RECLAIM_IDLE_MS` moves orders to the DLQ and marks them `failed`. They can
  be replayed (runbook "worker not consuming").
- **One api process per container.** Locally a single api replica saturates at roughly
  65–70 rps (measured with `make spike` on Docker Desktop/WSL2). Above that, requests queue:
  latency climbs into seconds, but nothing errors. Not profiled further.
- **No rate limiting or authentication.** Shopfloor sits behind the company gateway.
- **Agent guard not in place yet (ADR-0001).** `CODEOWNERS` and the `guard-agent-paths` CI check
  must exist before any agent identity is given write access to this repository.
