-- Orders move pending -> processing -> done | failed (ADR-0002).
-- items is a snapshot of what was ordered, with the unit price at order time.
CREATE TABLE orders (
    id          uuid PRIMARY KEY,
    customer_id text NOT NULL,
    items       jsonb NOT NULL,
    total_cents bigint NOT NULL CHECK (total_cents >= 0),
    status      text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'processing', 'done', 'failed')),
    attempts    integer NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- Serves GET /orders?status=... and the oldest-pending-order metric.
CREATE INDEX orders_status_created_at_idx ON orders (status, created_at);
