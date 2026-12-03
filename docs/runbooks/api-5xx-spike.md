# Runbook: API 5xx spike

- **Owner:** orders team
- **Last reviewed:** 2026-11-18

## Symptoms

- `http_requests_total{status=~"5.."}` rising on the api.
- Clients reporting 500 or 503 from `POST /orders` or the read endpoints.

## First five minutes

1. **Which status, which route?** 503 and 500 mean very different things here.

   ```bash
   curl -s localhost:8000/metrics | grep '^http_requests_total' | grep 'status="5'
   ```

   - **503** is deliberate: a dependency is down or the pool is exhausted. Go to step 2.
   - **500** is a bug or something unexpected. Go to step 3.

2. **503s: which dependency?**

   ```bash
   curl -s localhost:8000/readyz | jq
   dc logs --since 10m --no-log-prefix api | jq -c 'select(.event=="db.pool.timeout" or .event=="dependency.unreachable" or .event=="order.enqueue_failed")' | tail -20
   ```

   | You see | Go to |
   |---|---|
   | `db.pool.timeout` | [DB connection exhaustion](db-connection-exhaustion.md) |
   | `dependency.unreachable` with `dependency=postgres` | Check postgres container and Toxiproxy (below) |
   | `order.enqueue_failed` or `dependency=redis` | [Redis down](redis-down.md) |

3. **500s:** find the stack trace.

   ```bash
   dc logs --since 10m --no-log-prefix api | jq -r 'select(.event=="http.unhandled_error") | .error, .stack' | head -60
   ```

   If it started with a deploy, roll back first and debug after: [Deploy rollback](deploy-rollback.md).

## Check Toxiproxy before anything else (local / CI only)

Left-over toxics from a resilience drill have caused more "incidents" than real faults.

```bash
curl -s localhost:8474/proxies | jq 'map_values({enabled, toxics: [.toxics[].name]})'
curl -s -XPOST localhost:8474/reset   # removes all toxics, re-enables all proxies
```

## Notes

- `/healthz` will stay green during all of this. That is intended (ADR-0004): liveness never
  checks dependencies, so the api is not restarted because Postgres blipped.
- After a Postgres connection drop, expect a short burst of 503s as each stale pooled connection
  fails once and is discarded. It settles by itself within a few requests per replica.
