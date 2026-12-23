"""Contract of the calculation repository, run against every store that implements it."""

import os
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import boto3
import psycopg
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from moto import mock_aws
from psycopg_pool import ConnectionPool

from calculator_core.adapters.outbound.dynamodb_repository import DynamoDbCalculationRepository
from calculator_core.adapters.outbound.migrations import apply_migrations
from calculator_core.adapters.outbound.postgres_repository import PostgresCalculationRepository
from calculator_core.application.errors import InfrastructureError
from calculator_core.application.ports.calculation_repository import CalculationRepository
from calculator_core.domain.calculation import Calculation
from calculator_core.domain.history import HistoryCursor, cursor_for
from calculator_core.domain.operation import Operation
from tests.adapters.postgres_support import MIGRATIONS_DIR, reset_database
from tests.fakes import FIXED_NOW, history_table

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
TABLE = "history-test"


def _calculation(seconds: float, number: int, result: str = "3") -> Calculation:
    return Calculation(
        id=UUID(int=number),
        operation=Operation.DIV,
        operand_a=Decimal("1.5"),
        operand_b=Decimal("0.5"),
        result=Decimal(result),
        occurred_at=FIXED_NOW + timedelta(seconds=seconds),
        correlation_id="corr",
    )


def _postgres() -> Iterator[CalculationRepository]:
    if not DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set")
    with psycopg.connect(DATABASE_URL, autocommit=True) as admin:
        reset_database(admin)
        apply_migrations(admin, MIGRATIONS_DIR)
    with ConnectionPool(DATABASE_URL, min_size=1, max_size=2, open=True) as pool:
        yield PostgresCalculationRepository(pool)


def _dynamodb() -> Iterator[CalculationRepository]:
    with mock_aws():
        client = boto3.client(
            "dynamodb",
            region_name="us-east-2",
            aws_access_key_id="testing",
            aws_secret_access_key="testing",  # noqa: S106 - mocked service
        )
        client.create_table(**history_table(TABLE))
        yield DynamoDbCalculationRepository(client, TABLE)


@pytest.fixture(params=[_postgres, _dynamodb], ids=["postgres", "dynamodb"])
def repository(request: pytest.FixtureRequest) -> Iterator[CalculationRepository]:
    yield from request.param()


def _pages(repository: CalculationRepository, limit: int) -> list[Calculation]:
    rows: list[Calculation] = []
    after: HistoryCursor | None = None
    for _ in range(20):
        page = repository.list_after(limit, after)
        if not page:
            return rows
        rows.extend(page)
        after = cursor_for(page[-1])
    raise AssertionError("paging did not end")


@pytest.mark.parametrize(
    "value",
    ["3.000000000000000000000000000001", "2.500", "1234567890" * 4 + ".10", "-0.00"],
    ids=["many-decimals", "trailing-zeros", "over-38-digits", "negative-zero"],
)
def test_saved_calculation_is_read_back_unchanged(
    repository: CalculationRepository, value: str
) -> None:
    saved = replace(_calculation(0, 1, value), operand_a=Decimal(value))

    repository.save(saved)

    [row] = repository.list_after(10, None)
    assert row == saved
    stored = value.removeprefix("-") if Decimal(value).is_zero() else value
    assert (format(row.operand_a, "f"), format(row.result, "f")) == (stored, stored)


def test_saving_the_same_id_twice_keeps_the_first_row(repository: CalculationRepository) -> None:
    repository.save(_calculation(0, 1, "3"))
    repository.save(_calculation(5, 1, "99"))

    assert repository.list_after(10, None) == [_calculation(0, 1, "3")]


def test_order_ties_and_keyset_paging_without_repeat_or_skip(
    repository: CalculationRepository,
) -> None:
    # Whole seconds next to fractions, and equal times decided by the id.
    offsets = [(0.0, 1), (10.0, 2), (10.0, 3), (10.000001, 4), (20.0, 5)]
    for seconds, number in offsets:
        repository.save(_calculation(seconds, number))

    rows = _pages(repository, 2)

    assert [row.id.int for row in rows] == [5, 4, 3, 2, 1]


def test_a_page_larger_than_one_store_response_is_complete(
    repository: CalculationRepository,
) -> None:
    # A DynamoDB response holds at most 1 MB.
    for number in range(1, 6):
        repository.save(replace(_calculation(number, number), correlation_id="c" * 350_000))

    assert [row.id.int for row in repository.list_after(4, None)] == [5, 4, 3, 2]


def test_a_row_without_correlation_id_is_read_back(repository: CalculationRepository) -> None:
    saved = replace(_calculation(0, 1), correlation_id=None)

    repository.save(saved)

    assert repository.list_after(10, None) == [saved]


def _canceled(*codes: str) -> ClientError:
    response: Any = {
        "Error": {"Code": "TransactionCanceledException", "Message": "canceled"},
        "CancellationReasons": [{"Code": code} for code in codes],
    }
    return ClientError(response, "TransactWriteItems")


class FailingClient:
    """Raises the given errors in turn; moto does not produce conflicts or throttling."""

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.calls = 0

    def transact_write_items(self, **request: Any) -> None:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)

    def query(self, **request: Any) -> None:
        raise EndpointConnectionError(endpoint_url="https://dynamodb.invalid")


@pytest.mark.parametrize(
    "code", ["TransactionConflict", "ThrottlingError", "ProvisionedThroughputExceeded"]
)
def test_a_conflicting_or_throttled_save_is_retried(code: str) -> None:
    client = FailingClient(_canceled("None", code))
    waits: list[float] = []

    DynamoDbCalculationRepository(client, TABLE, sleep=waits.append).save(_calculation(0, 1))

    assert (client.calls, len(waits)) == (2, 1)


@pytest.mark.parametrize(
    ("error", "calls"),
    [
        (_canceled("TransactionConflict", "None"), 4),
        (_canceled("None", "ValidationError"), 1),
        (ClientError({"Error": {"Code": "AccessDeniedException"}}, "TransactWriteItems"), 1),
        (EndpointConnectionError(endpoint_url="https://dynamodb.invalid"), 1),
    ],
    ids=["retries-exhausted", "other-reason", "client-error", "network"],
)
def test_a_save_that_cannot_be_stored_raises(error: Exception, calls: int) -> None:
    client = FailingClient(*[error] * 5)
    repository = DynamoDbCalculationRepository(client, TABLE, sleep=lambda seconds: None)

    with pytest.raises(InfrastructureError):
        repository.save(_calculation(0, 1))

    assert client.calls == calls


def test_a_failed_read_raises() -> None:
    with pytest.raises(InfrastructureError):
        DynamoDbCalculationRepository(FailingClient(), TABLE).list_after(5, None)


def test_a_stored_item_that_cannot_be_parsed_raises() -> None:
    class CorruptClient:
        def query(self, **request: Any) -> dict[str, Any]:
            return {"Items": [{"sk": {"S": "not-a-sort-key"}}]}

    with pytest.raises(InfrastructureError):
        DynamoDbCalculationRepository(CorruptClient(), TABLE).list_after(5, None)
