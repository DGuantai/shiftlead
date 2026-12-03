# Shopfloor runbooks

| Runbook | Use when |
|---|---|
| [API 5xx spike](api-5xx-spike.md) | Error rate on the api jumps |
| [Worker not consuming](worker-not-consuming.md) | Orders accepted but not completing, queue lag growing |
| [DB connection exhaustion](db-connection-exhaustion.md) | 503s with `db.pool.timeout`, slow requests |
| [Redis down](redis-down.md) | `order.enqueue_failed`, workers logging `dependency.unreachable` for redis |
| [Deploy rollback](deploy-rollback.md) | A release is bad and needs to come back out |
| [Stuck pending orders](stuck-pending-orders.md) | Orders sit in `pending` and nothing picks them up |

All commands assume the repo root and the local Compose stack. Shorthand used throughout:

```bash
alias dc='docker compose --project-directory shopfloor -f shopfloor/compose.yaml'
```

Logs are JSON; `jq` makes them readable: `dc logs --no-log-prefix api | jq -c 'select(.level != "info")'`.
