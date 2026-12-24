from decimal import Decimal

import pytest

from calculator_core.adapters.outbound.dynamodb_repository import DynamoDbCalculationRepository
from calculator_core.adapters.outbound.in_memory_repository import InMemoryCalculationRepository
from calculator_core.application.use_cases.calculate import CalculateCommand
from calculator_core.application.use_cases.read_history import ReadHistoryQuery
from calculator_core.config.container import build_container
from calculator_core.config.settings import BACKEND_NAME, SettingsError, load_settings
from calculator_core.domain.operation import Operation

FULL = {
    "ENVIRONMENT": "dev",
    "SERVICE_NAME": "calc-add",
    "APP_SECRET_ARN": "arn:aws:secretsmanager:us-east-2:000000000000:secret:app",
    "DB_HOST": "db.internal",
    "DB_PORT": "5432",
    "DB_NAME": "calculator",
    "ALERT_TOPIC_ARN": "arn:aws:sns:us-east-2:000000000000:alerts",
    "CORS_ALLOWED_ORIGIN": "https://app.example.test",
}
REQUIRED = [name for name in FULL if name != "DB_PORT"]


def test_complete_environment_is_loaded() -> None:
    settings = load_settings(FULL)

    assert settings.environment == "dev"
    assert settings.db_port == 5432
    assert settings.cors_allowed_origin == "https://app.example.test"


@pytest.mark.parametrize("missing", REQUIRED)
def test_missing_required_value_outside_local_stops_the_start(missing: str) -> None:
    env = {name: value for name, value in FULL.items() if name != missing}

    with pytest.raises(SettingsError, match=missing):
        load_settings(env)


def test_blank_value_counts_as_missing() -> None:
    with pytest.raises(SettingsError, match="DB_HOST"):
        load_settings({**FULL, "DB_HOST": "  "})


def test_error_lists_every_problem_and_never_echoes_values() -> None:
    env = {**FULL, "DB_PORT": "not-a-number", "CORS_ALLOWED_ORIGIN": "*"}
    del env["DB_NAME"]

    with pytest.raises(SettingsError) as raised:
        load_settings(env)

    message = str(raised.value)
    assert "DB_NAME" in message
    assert "DB_PORT" in message
    assert "CORS_ALLOWED_ORIGIN" in message
    assert "not-a-number" not in message


def test_unknown_or_absent_environment_is_rejected() -> None:
    with pytest.raises(SettingsError, match="ENVIRONMENT"):
        load_settings({})
    with pytest.raises(SettingsError, match="ENVIRONMENT"):
        load_settings({**FULL, "ENVIRONMENT": "staging"})


def test_local_mode_needs_nothing_and_wires_in_memory_adapters() -> None:
    settings = load_settings({"ENVIRONMENT": "local"})
    container = build_container(settings)

    created = container.calculate.execute(CalculateCommand(Operation.ADD, Decimal(1), Decimal(2)))
    assert container.read_history.execute(ReadHistoryQuery()).items == [created]
    assert isinstance(container.repository, InMemoryCalculationRepository)


def test_backend_name_is_a_lowercase_constant_of_this_repository() -> None:
    assert BACKEND_NAME == "ecs"
    assert BACKEND_NAME.lower() == BACKEND_NAME


def test_redis_settings_default_and_custom() -> None:
    # Default values when absent
    settings_default = load_settings(FULL)
    assert settings_default.redis_host == ""
    assert settings_default.redis_port == 6379
    assert settings_default.redis_tls is True

    # Custom values
    custom_env = {
        **FULL,
        "REDIS_HOST": "cache.internal",
        "REDIS_PORT": "6380",
        "REDIS_TLS": "false",
    }
    settings_custom = load_settings(custom_env)
    assert settings_custom.redis_host == "cache.internal"
    assert settings_custom.redis_port == 6380
    assert settings_custom.redis_tls is False


DYNAMODB = {
    "ENVIRONMENT": "dev",
    "DATA_STORE": "dynamodb",
    "HISTORY_TABLE_NAME": "history",
    "SERVICE_NAME": "calc-add",
    "ALERT_TOPIC_ARN": FULL["ALERT_TOPIC_ARN"],
    "CORS_ALLOWED_ORIGIN": FULL["CORS_ALLOWED_ORIGIN"],
}


@pytest.mark.parametrize("missing", [name for name in DYNAMODB if name != "DATA_STORE"])
def test_dynamodb_requires_its_own_variables(missing: str) -> None:
    env = {name: value for name, value in DYNAMODB.items() if name != missing}

    with pytest.raises(SettingsError, match=missing):
        load_settings(env)


def test_dynamodb_wires_the_table_without_a_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-2")
    # Variables of the other store are ignored, even when invalid.
    settings = load_settings({**DYNAMODB, "REDIS_HOST": "cache.internal", "DB_PORT": "abc"})

    container = build_container(settings)

    assert isinstance(container.repository, DynamoDbCalculationRepository)
    assert container.cache is None


@pytest.mark.parametrize("store", [{}, {"DATA_STORE": ""}, {"DATA_STORE": "postgres"}])
def test_postgres_is_the_default_store(store: dict[str, str]) -> None:
    settings = load_settings({**FULL, **store, "HISTORY_TABLE_NAME": "ignored"})

    assert (settings.data_store, settings.history_table_name) == ("postgres", "")


@pytest.mark.parametrize("environment", ["local", "dev"])
def test_unknown_data_store_stops_the_start(environment: str) -> None:
    env = {**FULL, "ENVIRONMENT": environment, "DATA_STORE": "mysql"}

    with pytest.raises(SettingsError, match="DATA_STORE must be one of: postgres, dynamodb"):
        load_settings(env)


def test_invalid_redis_port_raises_settings_error() -> None:
    env = {**FULL, "REDIS_PORT": "abc"}
    with pytest.raises(SettingsError, match="REDIS_PORT"):
        load_settings(env)
