"""Settings shared by every Shopfloor process, with fail-fast loading (ADR-0004).

All configuration comes from environment variables. If anything is invalid we
log exactly one ``config.invalid`` line and exit with status 78 (EX_CONFIG), so
a bad deploy shows up as a restart loop instead of silent misbehaviour.
"""

import logging
import sys
from typing import Literal, Self

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from shopfloor_common.logging import log_event

EX_CONFIG = 78

Environment = Literal["local", "ci", "dev", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]

logger = logging.getLogger(__name__)


class BaseServiceSettings(BaseSettings):
    """Settings every process reads."""

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore", frozen=True)

    database_url: str = Field(pattern=r"^postgres(ql)?://")
    log_level: LogLevel = "INFO"
    service_version: str = Field(default="0.0.0-dev", min_length=1, max_length=64)
    environment: Environment = "local"

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value


class DatabasePoolSettings(BaseServiceSettings):
    db_pool_min: int = Field(default=2, ge=1, le=100)
    db_pool_max: int = Field(default=10, ge=1, le=200)

    @model_validator(mode="after")
    def _pool_bounds(self) -> Self:
        if self.db_pool_min > self.db_pool_max:
            raise ValueError("DB_POOL_MIN must be <= DB_POOL_MAX")
        return self


class QueueSettings(DatabasePoolSettings):
    redis_url: str = Field(pattern=r"^rediss?://")
    # MAXLEN ~ trimming drops entries whether or not they were acked (ADR-0002),
    # so refuse values small enough to make that likely.
    stream_maxlen: int = Field(default=100_000, ge=1_000)


def load_settings[S: BaseSettings](cls: type[S]) -> S:
    """Load settings from the environment or exit(78) after one ``config.invalid`` line."""
    try:
        return cls()
    except ValidationError as exc:
        problems = [
            {
                "field": ".".join(str(part) for part in err["loc"]).upper() or "(settings)",
                "error": err["msg"],
            }
            for err in exc.errors(include_url=False, include_input=False)
        ]
        log_event(
            logger,
            "config.invalid",
            "invalid configuration, exiting",
            level=logging.ERROR,
            error="; ".join(f"{p['field']}: {p['error']}" for p in problems),
            problems=problems,
        )
        sys.exit(EX_CONFIG)
