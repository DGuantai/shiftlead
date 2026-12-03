from prometheus_client import Counter, Gauge, Histogram

ORDERS_PROCESSED = Counter("orders_processed_total", "Orders completed by this worker")
ORDERS_FAILED = Counter(
    "orders_failed_total", "Processing attempts that raised (message left pending for retry)"
)
ORDERS_REDELIVERED = Counter(
    "orders_redelivered_total", "Pending entries reclaimed from an idle consumer"
)
ORDERS_DEAD_LETTERED = Counter(
    "orders_dead_lettered_total", "Entries moved to orders.dlq after MAX_DELIVERIES"
)
PROCESSING_DURATION = Histogram(
    "order_processing_duration_seconds",
    "Time from picking up an entry to acking it",
    buckets=(0.05, 0.1, 0.2, 0.3, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0),
)

# Queue state, read from Redis by every replica: aggregate with max(), not sum().
QUEUE_LAG = Gauge("queue_lag", "Entries in 'orders' not yet delivered to the group")
QUEUE_PENDING = Gauge("queue_pending", "Entries delivered but not acknowledged")
QUEUE_OLDEST_PENDING_SECONDS = Gauge(
    "queue_oldest_pending_seconds", "Age of the oldest unacknowledged entry"
)
QUEUE_DLQ_LENGTH = Gauge("queue_dlq_length", "Entries in orders.dlq")
ORDERS_PENDING_OLDEST_SECONDS = Gauge(
    "orders_pending_oldest_seconds", "Age of the oldest order in status 'pending' (Postgres)"
)
