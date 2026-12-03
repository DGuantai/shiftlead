import pytest

_SETTINGS_ENV = [
    "DATABASE_URL",
    "REDIS_URL",
    "DB_POOL_MIN",
    "DB_POOL_MAX",
    "WORKER_BATCH_SIZE",
    "WORK_TIME_MS",
    "RECLAIM_IDLE_MS",
    "MAX_DELIVERIES",
    "STREAM_MAXLEN",
    "CACHE_MAX_ITEMS",
    "LOG_LEVEL",
    "SERVICE_VERSION",
    "ENVIRONMENT",
]


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """An environment with none of the service settings set."""
    for name in _SETTINGS_ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


@pytest.fixture
def base_env(clean_env: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    clean_env.setenv("DATABASE_URL", "postgresql://u:secret@db:5432/shopfloor")
    clean_env.setenv("REDIS_URL", "redis://redis:6379/0")
    return clean_env
