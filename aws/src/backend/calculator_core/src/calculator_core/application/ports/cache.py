from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

CacheStatus = Literal["HIT", "MISS", "BYPASS"]
DEFAULT_CACHE_TTL_SECONDS = 3600


@dataclass(frozen=True)
class CacheResult:
    value: Decimal | None
    status: CacheStatus


def normalize_operand(value: Decimal) -> str:
    """Format decimal without trailing zeros so equivalent numbers produce the same string.

    Examples:
        Decimal('2.0') -> '2'
        Decimal('2.00') -> '2'
        Decimal('2.50') -> '2.5'
        Decimal('0.00') -> '0'
    """
    if value.is_zero():
        return "0"
    try:
        normalized = value.normalize()
        formatted = format(normalized, "f")
        if "." in formatted:
            formatted = formatted.rstrip("0").rstrip(".")
        return formatted
    except Exception:
        return str(value)


def format_cache_key(operation: str, operand_a: Decimal, operand_b: Decimal) -> str:
    """Produce a canonical cache key for an operation and operands.

    Key structure: calc:global:<operation>:<a>:<b>
    """
    op = operation.strip().lower()
    a_str = normalize_operand(operand_a)
    b_str = normalize_operand(operand_b)
    return f"calc:global:{op}:{a_str}:{b_str}"


class CalculationCache(ABC):
    """Outbound port for the calculation in-memory cache."""

    @abstractmethod
    def get(self, key: str) -> CacheResult:
        """Fetch result from cache. Returns CacheResult with status HIT, MISS, or BYPASS."""
        raise NotImplementedError

    @abstractmethod
    def set(self, key: str, value: Decimal, ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS) -> None:
        """Store result in cache with a TTL in seconds."""
        raise NotImplementedError
