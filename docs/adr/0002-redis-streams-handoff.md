# ADR-0002 — Redis Streams for the API → worker handoff

- **Status:** Accepted
- **Date:** 2026-12-03
- **Deciders:** repo owner

## Context

`POST /orders` validates the order, stores it and returns `202 Accepted`. Fulfilment happens
asynchronously in a pool of worker processes. The handoff between the API and the workers
needs:

- **At-least-once delivery.** An order accepted by the API must eventually be processed, even
  if a worker dies mid-message. Duplicates are acceptable if processing is idempotent; losses
  are not.
- **Consumer groups.** Several worker replicas share the load; each message goes to one of them.
- **Introspection.** We must be able to see lag (not yet delivered), pending (delivered, not
  acknowledged), and how long the oldest pending message has been idle, without custom code.
- **Reclaim.** Messages held by a dead consumer must be picked up by a live one.
- **Poison-message isolation.** A message that can never succeed must not block or loop forever.
- **Trace-context carriage.** Each message carries the caller's `traceparent` so a future tracing
  setup can connect the async hop (ADR-0004).
- **Local-first.** Runs in Docker Compose with no cloud dependency (ADR-0001).

## Decision drivers

1. No accepted order is silently lost.
2. Queue health is observable from the broker's own data structures.
3. Failure handling (reclaim, dead-lettering) is explicit and testable.
4. The broker is a separate dependency with its own failure surface, so we can practise
   incidents in which it, and not the database, is the cause.

## Options considered

| Option | For | Against |
|---|---|---|
| A. **Redis Streams** (`XADD`, `XREADGROUP`, `XACK`, `XAUTOCLAIM`) | Consumer groups, pending-entries list (PEL) with per-message idle time and delivery count, `XINFO`/`XPENDING` introspection, reclaim built in; trivial locally | Separate write from the database (dual write); trimming can drop un-acked entries; Redis durability depends on persistence settings |
| B. Redis lists (`BRPOP`, or the `BLMOVE` reliable-queue pattern) | Very simple; `BLMOVE` to a processing list gives basic at-least-once | No consumer groups, no delivery count, no idle time; reclaim and dead-lettering are hand-written and easy to get wrong; poor introspection |
| C. Azure Service Bus | Managed, durable, dead-lettering and delivery count built in, sessions | Not local-first (emulator is limited); every dev and eval run depends on the cloud; ties the app to Azure before the Azure move |
| D. Postgres queue (`SELECT … FOR UPDATE SKIP LOCKED`) | **Strongest alternative.** Enqueue in the same transaction as the order insert, so no dual write and no stuck-pending class of bug; one fewer moving part | Rejected because we want a **separate broker with its own failure surface** (Redis outages, trimming, persistence) to practise against, and first-class pending-entry signals (idle time, delivery count) that a table queue only has if we build them; polling load on the primary database grows with worker count |

## Decision

Use Redis Streams.

- **Stream** `orders`, **consumer group** `fulfilment`, created with `MKSTREAM` from ID `0` so
  entries written before the group existed are still processed.
- **Entry fields:** `order_id` (UUID), `enqueued_at` (epoch milliseconds), and `traceparent` when
  the API request carried one.
- **Consumers** are named `<hostname>-<pid>`, so two processes never share a name. A *new*
  container is a new consumer. A *restarted* container keeps its hostname and runs as pid 1, so
  it reuses its old name; that is harmless, because reads use `>` (new entries only): the
  predecessor's pending entries are never resumed by reading, only reclaimed by `XAUTOCLAIM`
  once idle, exactly like a dead consumer's. Consumers of processes that died without a clean
  shutdown stay listed in `XINFO CONSUMERS` with no pending entries; they are noise, not load.
- **Reading:** `XREADGROUP GROUP fulfilment <consumer> COUNT WORKER_BATCH_SIZE BLOCK 2000
  STREAMS orders >`. Messages in a batch are processed concurrently, each acked on its own.
- **Idempotent processing.** Every state change is guarded:
  `UPDATE orders SET status = … WHERE id = $1 AND status IN ('pending','processing')`.
  A message whose order is already `done` or `failed` is acknowledged without work.
- **`XACK` only after the database commit.** If we acked first and then crashed before the
  commit, the message would be gone and the order stuck: a loss. Acking after the commit means a
  crash between commit and ack causes a redelivery, which the idempotent guard turns into a
  no-op: a duplicate, which is safe.
- **Reclaim:** every 5 s each worker runs `XAUTOCLAIM orders fulfilment <consumer>
  RECLAIM_IDLE_MS 0-0 COUNT WORKER_BATCH_SIZE`. `RECLAIM_IDLE_MS` (default 15000) must be well
  above the longest legitimate processing time of one message (`WORK_TIME_MS` × 1.2 plus database
  time), otherwise live workers' messages are stolen and processed twice (safe, but wasted work
  and inflated `attempts`).
- **Dead-lettering:** after a claim, the worker reads the entry's delivery count from
  `XPENDING`. An entry that has already been delivered `MAX_DELIVERIES` times (default 3) without
  an ack, i.e. whose count after this claim exceeds `MAX_DELIVERIES`, is copied to the stream
  `orders.dlq` (original fields plus `source_id`, `deliveries` (the number of failed deliveries), `reason`, `dead_lettered_at`),
  its order (if the entry has a valid `order_id`) is marked `failed`, and the original is acked.
  Order of operations: mark failed → `XADD orders.dlq` → `XACK`; each step is idempotent or
  retried on the next reclaim, so a crash part-way through at worst duplicates a DLQ entry.
  Every processing error (malformed entry, unknown order, database error) takes the same path:
  no ack, reclaim, eventually DLQ. One code path is easier to reason about than a fast path for
  "non-retryable" errors.
- **Trimming:** every `XADD` (to `orders` by the API, to `orders.dlq` by the worker) uses
  `MAXLEN ~ STREAM_MAXLEN` (default 100000). **Trimming removes entries whether or not they have
  been acknowledged.** `STREAM_MAXLEN` must therefore be sized far above the worst backlog we can
  imagine (at 100 orders/s, 100000 entries is over 16 minutes of total worker outage). When
  `XAUTOCLAIM` reports a pending ID whose entry was trimmed, the worker logs
  `queue.entry_trimmed` with the ID; the order stays `pending` and shows in
  `orders_pending_oldest_seconds`.
- **Persistence:** Redis runs with `appendonly yes` (fsync every second), so a Redis restart loses
  at most about one second of acknowledged writes rather than everything since the last snapshot.
- **Queue metrics** exported by the worker: `queue_lag`, `queue_pending`,
  `queue_oldest_pending_seconds`, `queue_dlq_length`, plus processed / failed / redelivered /
  dead-lettered counters and a processing-duration histogram (ADR-0004).
- **Graceful shutdown:** on SIGTERM a worker stops reading, finishes the in-flight batch, and
  removes its consumer from the group if it holds no pending entries.

### Known flaw, accepted explicitly: the dual write

The API inserts the order into Postgres, commits, then `XADD`s to Redis. These are two writes to
two systems with no transaction spanning them. **If the `XADD` fails (Redis down, timeout,
network cut), the order is committed as `pending` and is never processed.** The API returns 503
and logs `order.enqueue_failed`; a client that retries creates a second order.

We accept this because:

- it is **observable**: `orders_pending_oldest_seconds` (from Postgres) rises while the queue
  metrics stay flat, a distinctive signature;
- it is a **realistic bug class** that real systems carry, and exactly the kind of incident the
  platform built around this app should be able to diagnose.

The fix path, when we choose to take it, is a **transactional outbox** (insert the order and an
outbox row in one transaction; a relay publishes outbox rows to the stream) or option D.

## Consequences

### Positive

- At-least-once delivery with a clear, testable ack discipline.
- Queue health is visible from Redis itself (`XINFO GROUPS`, `XPENDING`).
- Dead consumers' work is reclaimed automatically; poison messages end in `orders.dlq` instead of
  looping.

### Negative, with mitigations

| Consequence | Mitigation |
|---|---|
| Dual write can strand orders in `pending` | `orders_pending_oldest_seconds` metric; runbook "stuck pending orders"; outbox is the documented fix |
| `MAXLEN ~` can drop un-acked entries | Size `STREAM_MAXLEN` far above worst backlog; `queue.entry_trimmed` log; `queue_lag` alert threshold well below `STREAM_MAXLEN` |
| A dependency outage longer than about `MAX_DELIVERIES` × `RECLAIM_IDLE_MS` dead-letters healthy orders (they fail on the database, not on their content) | DLQ entries keep the original fields so they can be replayed; runbook covers replay; `queue_dlq_length` is watched |
| `RECLAIM_IDLE_MS` set below real processing time causes duplicate processing | Idempotent guard keeps it safe; documented constraint; `orders_redelivered_total` rising without worker restarts is the signal |
| Redis is a new stateful dependency to operate | `appendonly yes`; health check; runbook "Redis down" |
| Duplicate deliveries | Idempotent `WHERE status IN ('pending','processing')` on every transition |

## Revisit when

- **At the Azure move:** choose between Redis as a container app (cheap, we operate
  persistence), Azure Managed Redis (managed persistence and HA), or Azure Service Bus (native
  DLQ and delivery count, but a different API and no local parity).
- Stuck-pending orders appear **outside tests and drills**: implement the transactional outbox.

## Validation

- [ ] An order posted to the API reaches `done`. *Integration test
      `test_order_reaches_done`.*
- [ ] A worker killed with SIGKILL mid-message loses no order and completes none twice; its
      pending entries are reclaimed by another consumer. *Integration test
      `test_killed_worker_loses_nothing`.*
- [ ] A malformed entry lands in `orders.dlq` after `MAX_DELIVERIES` deliveries.
      *Integration test `test_malformed_entry_dead_lettered`; unit tests of
      `should_dead_letter`.*
- [ ] The done transition is idempotent: applying it twice changes the row once.
      *Integration test `test_mark_done_is_idempotent`; unit tests of the processor.*
- [ ] The processor never acks before the commit, and never acks when the commit fails.
      *Unit tests `test_ack_happens_after_commit`, `test_no_ack_when_commit_fails`.*
- [ ] Redis runs with `appendonly yes`. *Manual check: `redis-cli CONFIG GET appendonly`,
      listed in `shopfloor/README.md`.*
- [ ] Every `XADD` uses `MAXLEN ~ STREAM_MAXLEN`, and entries carry `traceparent` when given.
      *Integration test `test_stream_entry_carries_traceparent`; code review.*
- [ ] The worker exports every queue metric listed above. *Integration test
      `test_worker_metrics_exposed`.*
