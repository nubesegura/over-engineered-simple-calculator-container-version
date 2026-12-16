from dataclasses import dataclass
from decimal import Decimal

from calculator_core.application.errors import InfrastructureError
from calculator_core.application.ports.cache import (
    DEFAULT_CACHE_TTL_SECONDS,
    CalculationCache,
    format_cache_key,
)
from calculator_core.application.ports.calculation_repository import CalculationRepository
from calculator_core.application.ports.system import Clock, IdGenerator
from calculator_core.domain.calculation import Calculation
from calculator_core.domain.errors import CalculatorError
from calculator_core.domain.operation import Operation, validate_operand


@dataclass(frozen=True)
class CalculateCommand:
    operation: Operation
    operand_a: Decimal
    operand_b: Decimal
    correlation_id: str | None = None


class Calculate:
    def __init__(
        self,
        repository: CalculationRepository,
        clock: Clock,
        id_generator: IdGenerator,
        cache: CalculationCache | None = None,
        cache_ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
    ) -> None:
        self.repository = repository
        self.clock = clock
        self.id_generator = id_generator
        self.cache = cache
        self.cache_ttl_seconds = cache_ttl_seconds

    def execute(self, command: CalculateCommand) -> Calculation:
        validate_operand(command.operand_a)
        validate_operand(command.operand_b)
        cache_key = format_cache_key(command.operation.value, command.operand_a, command.operand_b)
        cached_entry = self.cache.get(cache_key) if self.cache is not None else None

        is_hit = (
            cached_entry is not None
            and cached_entry.status == "HIT"
            and cached_entry.value is not None
        )
        if is_hit and cached_entry is not None and cached_entry.value is not None:
            result = cached_entry.value
            cache_status = "HIT"
        else:
            result = command.operation.calculate(command.operand_a, command.operand_b)
            if cached_entry is not None:
                cache_status = cached_entry.status
                if cached_entry.status == "MISS" and self.cache is not None:
                    self.cache.set(cache_key, result, ttl_seconds=self.cache_ttl_seconds)
            else:
                cache_status = "BYPASS"

        calculation = Calculation(
            id=self.id_generator.new_id(),
            operation=command.operation,
            operand_a=command.operand_a,
            operand_b=command.operand_b,
            result=result,
            occurred_at=self.clock.now(),
            correlation_id=command.correlation_id,
            cache_status=cache_status,
        )
        self._save(calculation)
        return calculation

    def _save(self, calculation: Calculation) -> None:
        # The result is returned only after the row is stored: a 500 the client can retry
        # is preferred over a 200 whose calculation never reaches the history.
        try:
            self.repository.save(calculation)
        except CalculatorError:
            raise
        except Exception as error:
            raise InfrastructureError("The calculation could not be saved.", error) from error
