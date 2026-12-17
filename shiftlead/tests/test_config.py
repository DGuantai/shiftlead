import pytest
from pydantic import ValidationError

from shiftlead.config import Settings

ENV_VARS = [
    "SHIFTLEAD_COMPOSE_PROJECT",
    "SHIFTLEAD_PROMETHEUS_URL",
    "SHIFTLEAD_ALERTMANAGER_URL",
    "ANTHROPIC_API_KEY",
]


@pytest.fixture
def clean_env(monkeypatch):
    """Tests must not depend on the developer's shell or shiftlead/.env."""
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_defaults(clean_env):
    settings = Settings(_env_file=None)
    assert settings.compose_project == "shopfloor"
    assert settings.prometheus_url == "http://localhost:9090"
    assert settings.alertmanager_url == "http://localhost:9093"
    assert settings.anthropic_api_key is None


def test_values_come_from_prefixed_env(clean_env):
    clean_env.setenv("SHIFTLEAD_PROMETHEUS_URL", "http://prometheus:9090")
    clean_env.setenv("SHIFTLEAD_COMPOSE_PROJECT", "other")
    settings = Settings(_env_file=None)
    assert settings.prometheus_url == "http://prometheus:9090"
    assert settings.compose_project == "other"


def test_api_key_uses_standard_name_and_is_masked(clean_env):
    clean_env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-123")
    settings = Settings(_env_file=None)
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-ant-test-123"
    assert "sk-ant-test-123" not in str(settings)
    assert "sk-ant-test-123" not in repr(settings)


def test_prefixed_api_key_is_ignored(clean_env):
    clean_env.setenv("SHIFTLEAD_ANTHROPIC_API_KEY", "sk-ant-wrong-place")
    assert Settings(_env_file=None).anthropic_api_key is None


def test_bad_url_is_rejected(clean_env):
    clean_env.setenv("SHIFTLEAD_PROMETHEUS_URL", "localhost:9090")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_reads_env_file(clean_env, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "SHIFTLEAD_ALERTMANAGER_URL=http://am:9093\nANTHROPIC_API_KEY=sk-ant-file\n"
    )
    settings = Settings(_env_file=env_file)
    assert settings.alertmanager_url == "http://am:9093"
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-ant-file"
