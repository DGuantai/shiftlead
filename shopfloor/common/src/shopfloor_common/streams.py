"""Redis Streams names shared by the api (producer) and worker (consumer). See ADR-0002."""

ORDERS_STREAM = "orders"
FULFILMENT_GROUP = "fulfilment"
DLQ_STREAM = "orders.dlq"
