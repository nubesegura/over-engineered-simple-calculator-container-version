from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

import psycopg
import pytest
from psycopg_pool import ConnectionPool

from calculator_core.adapters.outbound.postgres_repository import PostgresCalculationRepository
from calculator_core.application.errors import InfrastructureError
from calculator_core.domain.calculation import Calculation
from calculator_core.domain.history import HistoryCursor
from calculator_core.domain.operation import Operation
from tests.fakes import FIXED_NOW


def _calculation(seconds: int, number: int, result: str = "3") -> Calculation:
    return Calculation(
        id=UUID(int=number),
        operation=Operation.DIV,
        operand_a=Decimal("1.5"),
        operand_b=Decimal("0.5"),
        result=Decimal(result),
        occurred_at=FIXED_NOW + timedelta(seconds=seconds),
        correlation_id="corr",
    )


class RecordingConnection:
    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.statements: list[tuple[str, tuple[Any, ...]]] = []

    def execute(self, query: str, params: tuple[Any, ...]) -> RecordingConnection:
        if self.fail:
            raise psycopg.OperationalError("connection lost")
        self.statements.append((query, params))
        return self

    def fetchall(self) -> list[tuple[Any, ...]]:
        return []


class RecordingPool:
    def __init__(self, fail: bool = False) -> None:
        self.connection_in_use = RecordingConnection(fail)

    @contextmanager
    def connection(self) -> Iterator[RecordingConnection]:
        yield self.connection_in_use


def _repository(pool: RecordingPool) -> PostgresCalculationRepository:
    return PostgresCalculationRepository(cast("ConnectionPool[Any]", pool))


def test_statements_are_constants_and_values_travel_only_as_parameters() -> None:
    pool = RecordingPool()
    repository = _repository(pool)
    hostile = Calculation(
        **{**_calculation(0, 1).__dict__, "correlation_id": "x'); DROP TABLE calculations;--"}
    )

    repository.save(hostile)
    repository.list_after(10, HistoryCursor(FIXED_NOW, UUID(int=7)))

    for query, params in pool.connection_in_use.statements:
        assert query.count("%s") == len(params)
        assert "DROP TABLE" not in query
        assert str(UUID(int=1)) not in query
    assert "ON CONFLICT (calculation_id) DO NOTHING" in pool.connection_in_use.statements[0][0]
    assert "(occurred_at, calculation_id) < (%s, %s)" in pool.connection_in_use.statements[1][0]


def test_driver_failures_become_infrastructure_errors() -> None:
    repository = _repository(RecordingPool(fail=True))

    with pytest.raises(InfrastructureError):
        repository.save(_calculation(0, 1))
    with pytest.raises(InfrastructureError):
        repository.list_after(5, None)
