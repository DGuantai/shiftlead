"""All Shiftlead settings in one place.

Values come from environment variables, or from a ``.env`` file in the folder
the command runs in (``make sl-*`` targets run in ``shiftlead/``). Shiftlead's
own settings start with ``SHIFTLEAD_``; the Claude API key keeps the standard
name ``ANTHROPIC_API_KEY``.
"""

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SHIFTLEAD_",
        env_file=".env",
        extra="ignore",
        frozen=True,
    )

    # The only Docker Compose project the agent may look at.
    compose_project: str = Field(default="shopfloor", min_length=1)

    # The local monitoring stack (make obs-up).
    prometheus_url: str = Field(default="http://localhost:9090", pattern=r"^https?://")
    alertmanager_url: str = Field(default="http://localhost:9093", pattern=r"^https?://")

    # SecretStr prints as '**********', so the key can't leak into logs or
    # tracebacks by accident. validation_alias skips the SHIFTLEAD_ prefix.
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")


@lru_cache
def get_settings() -> Settings:
    """Load settings once per process and reuse them."""
    return Settings()
