from pydantic import Field

from shopfloor_common.config import QueueSettings


class WorkerSettings(QueueSettings):
    worker_batch_size: int = Field(default=10, ge=1, le=1000)
    # Simulated fulfilment time per order, +/-20% jitter.
    work_time_ms: int = Field(default=200, ge=0, le=600_000)
    # Must stay well above the longest legitimate processing time (ADR-0002).
    reclaim_idle_ms: int = Field(default=15_000, ge=1_000)
    max_deliveries: int = Field(default=3, ge=1, le=100)
