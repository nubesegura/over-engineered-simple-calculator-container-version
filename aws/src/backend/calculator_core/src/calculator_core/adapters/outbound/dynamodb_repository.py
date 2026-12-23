"""DynamoDB implementation of the calculation repository (one table, no index).

A save writes two items in one transaction: the history row, whose sort key is
`<UTC time>#<id>` so that key order is the history order, and a marker keyed by the id,
which makes a second save of that id a no-op even with another time. Decimals are stored
as text: DynamoDB numbers hold 38 digits at most and drop trailing zeros.
"""

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from calculator_core.application.errors import InfrastructureError
from calculator_core.domain.calculation import Calculation
from calculator_core.domain.history import HistoryCursor
from calculator_core.domain.operation import Operation

logger = logging.getLogger(__name__)

# One SDK call takes about 21 s at most, under the 60 s load balancer timeout. There is no overall
# deadline for the canceled-save retries or the query pages. The pool holds one connection for
# each of the 40 worker threads that serve requests.
CLIENT_CONFIG = Config(
    connect_timeout=2,
    read_timeout=5,
    retries={"total_max_attempts": 3, "mode": "standard"},
    max_pool_connections=40,
)

_HISTORY_PARTITION = "HISTORY"
_MARKER_PREFIX = "ID#"
_MARKER_SORT_KEY = "ID"
# The SDK does not retry a canceled transaction, so these reasons are retried here.
_RETRYABLE_REASONS = {"TransactionConflict", "ThrottlingError", "ProvisionedThroughputExceeded"}
_MAX_RETRIES = 3
_BACKOFF_SECONDS = 0.05


class DynamoDbCalculationRepository:
    def __init__(
        self, client: Any, table_name: str, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self._client = client
        self._table_name = table_name
        self._sleep = sleep

    def save(self, calculation: Calculation) -> None:
        # The marker goes first: the cancellation reasons come in the order of the items.
        items = [
            {
                "Put": {
                    "TableName": self._table_name,
                    "Item": _marker_item(calculation.id),
                    "ConditionExpression": "attribute_not_exists(pk)",
                }
            },
            {"Put": {"TableName": self._table_name, "Item": _history_item(calculation)}},
        ]
        for retry in range(_MAX_RETRIES + 1):
            try:
                self._client.transact_write_items(TransactItems=items)
                return
            except ClientError as error:
                reasons = [
                    reason.get("Code", "None")
                    for reason in error.response.get("CancellationReasons", [])
                ]
                if reasons[:1] == ["ConditionalCheckFailed"]:
                    return  # The id is already stored; the first row stays.
                failures = set(reasons) - {"None"}
                if retry == _MAX_RETRIES or not failures or failures - _RETRYABLE_REASONS:
                    raise InfrastructureError(
                        "The calculation could not be saved.", error
                    ) from error
                logger.warning("Save canceled; retry %d of %d.", retry + 1, _MAX_RETRIES)
                self._sleep(_BACKOFF_SECONDS * 2**retry)
            except BotoCoreError as error:
                raise InfrastructureError("The calculation could not be saved.", error) from error

    def list_after(self, limit: int, after: HistoryCursor | None) -> list[Calculation]:
        condition = "pk = :pk"
        values = {":pk": {"S": _HISTORY_PARTITION}}
        if after is not None:
            condition += " AND sk < :sk"
            values[":sk"] = {"S": _sort_key(after.occurred_at, after.calculation_id)}
        request: dict[str, Any] = {
            "TableName": self._table_name,
            "KeyConditionExpression": condition,
            "ExpressionAttributeValues": values,
            "ConsistentRead": True,
            "ScanIndexForward": False,
        }
        rows: list[Calculation] = []
        try:
            while True:
                response = self._client.query(**request, Limit=limit - len(rows))
                rows.extend(_to_calculation(item) for item in response["Items"])
                last_key = response.get("LastEvaluatedKey")
                if last_key is None or len(rows) >= limit:
                    return rows
                request["ExclusiveStartKey"] = last_key
        except (
            ClientError,
            BotoCoreError,
            KeyError,
            ValueError,
            ArithmeticError,  # a decimal that cannot be parsed
        ) as error:
            raise InfrastructureError("The history could not be read.", error) from error


def _sort_key(occurred_at: datetime, calculation_id: UUID) -> str:
    # Fixed width: without `timespec`, a zero fraction is dropped and the text order breaks.
    instant = occurred_at.astimezone(UTC).isoformat(timespec="microseconds")
    return f"{instant}#{calculation_id}"


def _marker_item(calculation_id: UUID) -> dict[str, Any]:
    return {"pk": {"S": f"{_MARKER_PREFIX}{calculation_id}"}, "sk": {"S": _MARKER_SORT_KEY}}


def _history_item(calculation: Calculation) -> dict[str, Any]:
    item = {
        "pk": {"S": _HISTORY_PARTITION},
        "sk": {"S": _sort_key(calculation.occurred_at, calculation.id)},
        "operation": {"S": calculation.operation.value},
        "operand_a": {"S": _decimal_text(calculation.operand_a)},
        "operand_b": {"S": _decimal_text(calculation.operand_b)},
        "result": {"S": _decimal_text(calculation.result)},
    }
    if calculation.correlation_id is not None:
        item["correlation_id"] = {"S": calculation.correlation_id}
    return item


def _decimal_text(value: Decimal) -> str:
    # Negative zero is stored as zero, as PostgreSQL does.
    return format(value.copy_abs() if value.is_zero() else value, "f")


def _to_calculation(item: dict[str, Any]) -> Calculation:
    occurred_at, calculation_id = item["sk"]["S"].split("#")
    correlation_id = item.get("correlation_id")
    return Calculation(
        id=UUID(calculation_id),
        operation=Operation(item["operation"]["S"]),
        operand_a=Decimal(item["operand_a"]["S"]),
        operand_b=Decimal(item["operand_b"]["S"]),
        result=Decimal(item["result"]["S"]),
        occurred_at=datetime.fromisoformat(occurred_at),
        correlation_id=None if correlation_id is None else correlation_id["S"],
    )
