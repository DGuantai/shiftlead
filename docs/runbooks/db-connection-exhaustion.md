# Runbook: DB connection exhaustion

- **Owner:** platform on-call
- **Last reviewed:** 2026-10-27

## Symptoms

- api returning 503 `{"detail":"database busy, retry later"}`.
- Log events `db.pool.timeout`; `db_pool_timeouts_total` increasing.
- `db_pool_connections_in_use` pinned at `db_pool_max`, `db_pool_requests_waiting` > 0.
- Latency on every DB-backed route goes up together.

## Why it happens

Each process has a pool of `DB_POOL_MAX` connections (default 10). Requests wait up to 5 s for
one, then fail. The pool runs dry when queries get slower (each one holds a connection longer)
or traffic rises. See ADR-0003.

## Steps

1. **Is the database slow, or are we just busy?**

   ```bash
   dc exec postgres psql -U shopfloor -d shopfloor -c \
     "SELECT application_name, state, count(*), max(now() - query_start) AS longest
        FROM pg_stat_activity WHERE datname = 'shopfloor' GROUP BY 1, 2 ORDER BY 3 DESC"
   ```

   Long `active` queries: find and fix the slow query (or the lock it waits on). Many `idle`
   connections and still timeouts: look at the network path.

2. **Network path (local/CI):** a latency or bandwidth toxic on the `postgres` proxy produces
   exactly this picture.

   ```bash
   curl -s localhost:8474/proxies/postgres | jq '.toxics'
   ```

3. **Short-term relief:** raise `DB_POOL_MAX` in `shopfloor/.env` and `make up`. Keep
   `DB_POOL_MAX × (api replicas + worker replicas)` well under Postgres `max_connections`
   (100 by default), or you move the problem into Postgres.

4. **Shed load** if it's traffic: the api has no rate limiter, so this means upstream.

## Don't

- Don't restart Postgres to "clear connections". Every process reconnects at once and you get
  the same exhaustion plus a cold cache.
