import json
import logging

import pytest

from shopfloor_api.settings import ApiSettings
from shopfloor_common.config import EX_CONFIG, load_settings
from shopfloor_common.logging import JsonFormatter
from shopfloor_worker.settings import WorkerSettings


def test_defaults(base_env):
    settings = WorkerSettings()
    assert settings.worker_batch_size == 10
    assert settings.work_time_ms == 200
    assert settings.reclaim_idle_ms == 15_000
    assert settings.max_deliveries == 3
    assert settings.stream_maxlen == 100_000
    assert settings.db_pool_min == 2
    assert settings.db_pool_max == 10
    assert settings.log_level == "INFO"
    assert settings.environment == "local"


def test_values_are_parsed_from_env(base_env):
    base_env.setenv("WORKER_BATCH_SIZE", "25")
    base_env.setenv("LOG_LEVEL", "debug")
    base_env.setenv("ENVIRONMENT", "ci")
    settings = WorkerSettings()
    assert settings.worker_batch_size == 25
    assert settings.log_level == "DEBUG"
    assert settings.environment == "ci"


def test_cache_zero_means_unbounded_and_is_allowed(base_env):
    base_env.setenv("CACHE_MAX_ITEMS", "0")
    assert ApiSettings().cache_max_items == 0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WORKER_BATCH_SIZE", "abc"),
        ("WORKER_BATCH_SIZE", "0"),
        ("RECLAIM_IDLE_MS", "10"),
        ("MAX_DELIVERIES", "0"),
        ("STREAM_MAXLEN", "10"),
        ("LOG_LEVEL", "chatty"),
        ("ENVIRONMENT", "prod"),
        ("DATABASE_URL", "mysql://x"),
        ("REDIS_URL", "http://redis"),
    ],
)
def test_invalid_values_are_rejected(base_env, name, value):
    base_env.setenv(name, value)
    with pytest.raises(ValueError):
        WorkerSettings()


def test_pool_min_must_not_exceed_max(base_env):
    base_env.setenv("DB_POOL_MIN", "20")
    base_env.setenv("DB_POOL_MAX", "5")
    with pytest.raises(ValueError, match="DB_POOL_MIN"):
        WorkerSettings()


def test_missing_required_url_is_rejected(clean_env):
    clean_env.setenv("REDIS_URL", "redis://redis:6379/0")
    with pytest.raises(ValueError):
        WorkerSettings()


def test_invalid_settings_exit_78(base_env, caplog):
    """ADR-0004: one config.invalid line, then exit 78."""
    base_env.setenv("WORKER_BATCH_SIZE", "abc")
    with caplog.at_level(logging.INFO), pytest.raises(SystemExit) as exc_info:
        load_settings(WorkerSettings)
    assert exc_info.value.code == EX_CONFIG == 78

    records = [r for r in caplog.records if getattr(r, "event", None) == "config.invalid"]
    assert len(records) == 1
    line = json.loads(JsonFormatter("worker", "test").format(records[0]))
    assert line["event"] == "config.invalid"
    assert "WORKER_BATCH_SIZE" in line["error"]


def test_config_invalid_never_logs_secret_values(base_env, caplog):
    base_env.setenv("DATABASE_URL", "mysql://user:hunter2@db/x")
    with caplog.at_level(logging.INFO), pytest.raises(SystemExit):
        load_settings(WorkerSettings)
    rendered = "".join(JsonFormatter("worker", "test").format(r) for r in caplog.records)
    assert "DATABASE_URL" in rendered
    assert "hunter2" not in rendered
