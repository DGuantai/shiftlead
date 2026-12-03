from pydantic import Field

from shopfloor_common.config import QueueSettings


class ApiSettings(QueueSettings):
    # 0 means unbounded. Accepted operational risk, owned by config review (ADR-0004).
    cache_max_items: int = Field(default=1000, ge=0)
