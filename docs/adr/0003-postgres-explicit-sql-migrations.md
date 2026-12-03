# ADR-0003 — PostgreSQL, explicit SQL, and forward-only migrations

- **Status:** Accepted
- **Date:** 2026-12-03
- **Deciders:** repo owner

## Context

Shopfloor stores two things: a product catalogue (about fifty rows, read-heavy) and orders
(write-heavy, with a status that the worker moves through `pending → processing → done|failed`).
The queries are few and known in advance: insert an order, look one up, list by status, and
guarded status transitions that must be idempotent (ADR-0002).

Schema changes must be applied safely when several replicas of the API and worker start at once,
and a failed change must be loud. We also expect to want `pgvector` later (the agent platform
may store embeddings next to operational data) and do not want an image change to be the
blocker when that happens.

## Decision drivers

1. Every query that runs in production is visible, reviewable SQL.
2. Concurrent deploys cannot apply a migration twice or interleave two migrations.
3. A broken migration stops the release instead of producing a half-working one.
4. Connection usage is bounded and its exhaustion is observable.
5. Few dependencies, easy to read for someone new to the codebase.

## Options considered

| Option | For | Against |
|---|---|---|
| A. SQLAlchemy ORM + Alembic | Familiar to many; autogenerate migrations; rich ecosystem | Queries are generated, so the guarded `UPDATE … WHERE status IN (…)` that correctness depends on is one abstraction away; autogenerate needs review anyway; heavy for two tables |
| B. Alembic without the ORM | Mature migration runner with history and branching | Python migration files for SQL-only changes; branching we do not need; still a framework to learn for a forward-only, linear history |
| C. Migrations run at app startup | No extra service; always in sync | **Races between replicas** starting together; a failing migration becomes a crash loop in every replica, burying the real error in restart noise; the app needs DDL privileges at runtime |
| D. **Plain-SQL files applied by a one-shot `migrate` service** | Linear, reviewable SQL; one process applies migrations under a lock; app runs without DDL privileges; failure is a single failed job, easy to read | We maintain a small runner; no autogenerate; no down-migrations |

## Decision

- **PostgreSQL 16** using the image `pgvector/pgvector:pg16`. It is stock Postgres 16 with the
  `vector` extension available but **not** created; enabling it later is a migration, not an
  image change.
- **psycopg 3 with explicit SQL**, no ORM. Queries live next to the code that uses them, as
  string constants with server-side parameters.
- **Connection pooling with `psycopg_pool`**, sized by `DB_POOL_MIN` (default 2) and
  `DB_POOL_MAX` (default 10) per process. Checkout waits at most 5 s; after that the request
  fails fast.
- **Forward-only, plain-SQL migrations** in `shopfloor/migrations/NNNN_name.sql`, applied in
  lexical order by a **one-shot `migrate` service** (`python -m shopfloor_common.migrate`) that:
  - takes a Postgres **session advisory lock** (`pg_advisory_lock`) for the whole run, so
    concurrent runs serialise instead of racing;
  - records each applied version, name and SHA-256 checksum in `schema_migrations`;
  - applies each file and its `schema_migrations` row in **one transaction**;
  - skips versions already applied, and **fails** if an applied file's checksum has changed
    (applied migrations are immutable; fix forward with a new file).
- In Compose, api and worker `depends_on: migrate: condition: service_completed_successfully`.
  **A failing migration blocks api and worker startup by design.**

### Failure mode: pool exhaustion

When all `DB_POOL_MAX` connections are checked out (slow queries, a latency fault on the
database link, a burst of traffic), new requests wait up to 5 s and then raise `PoolTimeout`.
The API maps this to `503`, logs `event=db.pool.timeout` and increments
`db_pool_timeouts_total`. Pool usage is exported as `db_pool_size`,
`db_pool_connections_in_use` and `db_pool_requests_waiting`. A pool that is too small looks like
latency; a pool that is too large across replicas exhausts Postgres `max_connections` instead,
so `DB_POOL_MAX` × replicas must stay under it with headroom for the migrate job and humans.

### Rollback strategy for forward-only migrations

We never roll the schema back. We roll the **code** back, and keep the schema compatible with
both the old and the new code by **expand/contract**:

1. *Expand:* add new columns/tables as nullable or with defaults; never rename or drop in the
   same release that changes the code.
2. Deploy code that writes both shapes and reads the new one.
3. Backfill.
4. *Contract:* in a later release, once no running code reads the old shape, drop it.

A code rollback is then always safe against the current schema. A migration that is wrong is
fixed by a new migration.

## Consequences

### Positive

- Every statement the database sees is readable in review.
- Concurrent deploys are safe; a migration either applies completely or not at all.
- Runtime roles need no DDL privileges (enforced when we move to managed Postgres).

### Negative, with mitigations

| Consequence | Mitigation |
|---|---|
| We own a small migration runner | Kept to one module (about 140 lines with docstrings), unit tested for ordering and checksum logic; idempotency checked by running it twice |
| No down-migrations | Expand/contract policy above; code rollback, not schema rollback |
| Explicit SQL means more boilerplate than an ORM | Two tables; queries centralised per module |
| Pool exhaustion presents as latency, then 503s | `db.pool.timeout` event, pool metrics, runbook "DB connection exhaustion" |
| A migration that takes a long lock blocks api/worker startup | Review rule: long-running DDL uses `CONCURRENTLY` (which cannot run in a transaction and therefore needs its own file and a runner flag, added when first needed) |

## Revisit when

- The schema grows past roughly a dozen tables or starts needing generated queries
  (dynamic filters, reporting): reconsider an ORM or Alembic.
- We need `CREATE INDEX CONCURRENTLY` or other non-transactional DDL in a migration.

## Validation

- [ ] Running migrate twice applies nothing the second time and exits 0.
      *Manual check `make migrate` twice, listed in `shopfloor/README.md`; unit tests of
      migration discovery and checksum verification.*
- [ ] An edited, already-applied migration makes migrate fail. *Unit test
      `test_changed_checksum_is_rejected`.*
- [ ] api and worker do not start until migrate has completed successfully. *`compose.yaml`
      `depends_on: service_completed_successfully`; manual check listed in the README.*
- [ ] Pool exhaustion produces `db.pool.timeout` and a 503, and pool metrics are on `/metrics`.
      *Unit test `test_pool_timeout_maps_to_503`; integration test
      `test_api_metrics_exposed`.*
- [ ] The database image is `pgvector/pgvector:pg16`. *`compose.yaml`, code review.*
