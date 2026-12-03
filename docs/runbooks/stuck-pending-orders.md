# Runbook: stuck pending orders

- **Owner:** orders team
- **Last reviewed:** 2026-06-12

## Symptoms

- `orders_pending_age_seconds` on the worker metrics keeps rising (alert: > 120 s).
- Customers asking why an order says `pending` for minutes.
- Queue metrics look healthy: `queue_lag` near 0, workers processing other orders.

That last combination is the tell: the order is in Postgres but **not in the stream**. This is
the dual-write gap from ADR-0002. Usually a Redis blip during `POST /orders`
(`order.enqueue_failed` in the api logs).

## Find them

```bash
dc exec postgres psql -U shopfloor -d shopfloor -c \
  "SELECT id, customer_id, created_at FROM orders
    WHERE status = 'pending' AND created_at < now() - interval '2 minutes'
    ORDER BY created_at"
```

Cross-check with the api logs if you can:

```bash
dc logs --since 2h --no-log-prefix api | jq -r 'select(.event=="order.enqueue_failed") | .order_id'
```

## Requeue

```bash
make requeue-pending OLDER_THAN=2m
```

This re-adds each stuck order to the `orders` stream. It is safe to run twice: the worker
skips orders that are no longer pending.

## Before closing the incident

- Check how many requeued orders were duplicates of a client retry (same `customer_id` and
  items, created seconds apart). Those need a human decision. Don't cancel them automatically.
- If this keeps happening, the fix is the transactional outbox (ADR-0002), not more requeueing.
