# Runbook: Redis down

- **Owner:** orders team
- **Last reviewed:** 2026-11-18

## Symptoms

- `POST /orders` returns 503 `order could not be queued`; api logs `order.enqueue_failed`.
- Workers log `dependency.unreachable` with `dependency=redis` and back off (up to 5 s).
- `/readyz` shows `"redis": "fail"`.
- Reads (`GET /orders`, `GET /products`) keep working.

## Important: orders created during the outage

Because of the dual write (ADR-0002), every `order.enqueue_failed` is an order that **was
committed to Postgres as `pending` but never reached the stream**. It will not be processed by
itself. Clients that retried will also have created a second order.

After Redis is back, follow [Stuck pending orders](stuck-pending-orders.md) to requeue them.
Grab the list of affected ids now:

```bash
dc logs --since 1h --no-log-prefix api | jq -r 'select(.event=="order.enqueue_failed") | .order_id' > /tmp/enqueue_failed.txt
```

## Steps

1. Check the container: `dc ps redis`, `dc logs --tail 50 redis`.
2. Check the proxy (local/CI): `curl -s localhost:8474/proxies/redis | jq '{enabled, toxics}'`.
3. Restart if needed: `dc restart redis`. With `appendonly yes` the stream and the consumer
   group survive the restart; at most ~1 s of writes can be lost.
4. Confirm workers resumed: `orders_processed_total` moving again, `queue_lag` falling.
5. Requeue stranded orders (see above).

## If the data is gone

If the `redisdata` volume was lost, the stream and group are gone too. Workers recreate the
group automatically. Every order that was `pending` or `processing` at the time must be
requeued from Postgres. Use the stuck-pending runbook with no age filter.
