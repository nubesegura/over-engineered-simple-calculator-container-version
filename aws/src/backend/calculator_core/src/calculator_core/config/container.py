"""Composition root: the only place that wires adapters to use cases."""

from dataclasses import dataclass

import boto3

from calculator_core.adapters.outbound.dynamodb_repository import (
    CLIENT_CONFIG,
    DynamoDbCalculationRepository,
)
from calculator_core.adapters.outbound.in_memory_cache import InMemoryCalculationCache
from calculator_core.adapters.outbound.in_memory_repository import InMemoryCalculationRepository
from calculator_core.adapters.outbound.postgres_repository import (
    PostgresCalculationRepository,
    create_pool,
)
from calculator_core.adapters.outbound.redis_cache import RedisCalculationCache
from calculator_core.adapters.outbound.secrets_manager_credentials import (
    SecretsManagerCredentialsProvider,
)
from calculator_core.adapters.outbound.sns_error_notifier import LogErrorNotifier, SnsErrorNotifier
from calculator_core.adapters.outbound.system import SystemClock, UuidGenerator
from calculator_core.application.ports.cache import CalculationCache
from calculator_core.application.ports.calculation_repository import CalculationRepository
from calculator_core.application.ports.error_notifier import ErrorNotifier
from calculator_core.application.use_cases.calculate import Calculate
from calculator_core.application.use_cases.read_history import ReadHistory
from calculator_core.config.settings import DYNAMODB, Settings


@dataclass(frozen=True)
class Container:
    settings: Settings
    repository: CalculationRepository
    notifier: ErrorNotifier
    calculate: Calculate
    read_history: ReadHistory
    cache: CalculationCache | None = None


def build_container(settings: Settings) -> Container:
    repository, notifier = _outbound_adapters(settings)
    cache = _cache_adapter(settings)
    return Container(
        settings=settings,
        repository=repository,
        notifier=notifier,
        cache=cache,
        calculate=Calculate(repository, SystemClock(), UuidGenerator(), cache=cache),
        read_history=ReadHistory(repository),
    )


def _cache_adapter(settings: Settings) -> CalculationCache | None:
    if settings.redis_host:
        return RedisCalculationCache(
            host=settings.redis_host,
            port=settings.redis_port,
            ssl=settings.redis_tls,
        )
    if settings.is_local:
        return InMemoryCalculationCache()
    return None


def _outbound_adapters(settings: Settings) -> tuple[CalculationRepository, ErrorNotifier]:
    if settings.is_local:
        return InMemoryCalculationRepository(), LogErrorNotifier()
    notifier = SnsErrorNotifier(boto3.client("sns"), settings.alert_topic_arn)
    if settings.data_store == DYNAMODB:
        client = boto3.client("dynamodb", config=CLIENT_CONFIG)
        return DynamoDbCalculationRepository(client, settings.history_table_name), notifier
    provider = SecretsManagerCredentialsProvider(
        settings.app_secret_arn, boto3.client("secretsmanager")
    )
    pool = create_pool(settings.db_host, settings.db_port, settings.db_name, provider)
    return PostgresCalculationRepository(pool), notifier
