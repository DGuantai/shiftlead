# Runbook: worker not consuming

- **Owner:** orders team
- **Last reviewed:** 2026-11-02

## Symptoms

- `queue_lag` climbing on the worker `/metrics` (ports 9101/9102 locally).
- `orders_processed_total` flat.
- Orders stay `pending` for longer than a few seconds.

## Triage

1. **Are the workers running at all?**

   ```bash
   dc ps worker
   dc logs --since 15m --no-log-prefix worker | jq -c 'select(.level!="info")' | tail -30
   ```

   A worker in a restart loop with `event=config.invalid` has bad configuration. The log line
   names the field. Fix the env var and `make up` again. Do not "fix" it by removing the
   validation.

2. **Can they reach Redis?** Look for `dependency.unreachable` with `dependency=redis`. If yes, go to
   [Redis down](redis-down.md).

3. **What does Redis think?**

   ```bash
   dc exec redis redis-cli XINFO GROUPS orders
   dc exec redis redis-cli XINFO CONSUMERS orders fulfilment
   dc exec redis redis-cli XPENDING orders fulfilment
   ```

   - `lag` high, `pending` low: nobody is reading. Workers down, or stuck before `XREADGROUP`.
   - `pending` high, consumers with large `idle`: messages are held by dead consumers. Live
     workers reclaim them after `RECLAIM_IDLE_MS` (15 s by default); if that's not happening,
     check that live workers exist at all.
   - **No `fulfilment` group:** someone deleted the stream or group. Workers recreate it from
     ID 0 on their next read; check `XINFO GROUPS` again in 10 s.

4. **Are they consuming but failing?** `orders_failed_total` rising means processing raises.

   ```bash
   dc logs --since 15m --no-log-prefix worker | jq -c 'select(.event=="order.processing_failed") | {order_id, error}' | sort | uniq -c | sort -rn | head
   ```

   Database errors here usually mean [DB connection exhaustion](db-connection-exhaustion.md)
   or a Postgres problem. Failed entries are retried and, after `MAX_DELIVERIES`, moved to
   `orders.dlq` (`queue_dlq_length`).

## Restarting workers

Safe at any time: un-acked work is reclaimed by the other replica.

```bash
dc restart worker
```

## Replaying the DLQ

Only after the cause is fixed. Each DLQ entry has the original `order_id`; the order was marked
`failed`. To retry one:

```bash
dc exec postgres psql -U shopfloor -d shopfloor -c "UPDATE orders SET status='pending' WHERE id='<order_id>' AND status='failed'"
dc exec redis redis-cli XADD orders MAXLEN '~' 100000 '*' order_id <order_id> enqueued_at $(date +%s000)
```
