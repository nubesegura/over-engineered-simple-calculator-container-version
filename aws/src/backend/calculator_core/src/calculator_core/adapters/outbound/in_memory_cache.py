import time
from collections.abc import Callable
from decimal import Decimal

from calculator_core.application.ports.cache import (
    DEFAULT_CACHE_TTL_SECONDS,
    CacheResult,
    CalculationCache,
)


class InMemoryCalculationCache(CalculationCache):
    """In-memory cache adapter implementing CalculationCache with TTL expiration.

    Primarily used for testing and offline execution.
    """

    def __init__(self, time_provider: Callable[[], float] | None = None) -> None:
        self._time_provider = time_provider or time.time
        self._store: dict[str, tuple[Decimal, float]] = {}

    def get(self, key: str) -> CacheResult:
        entry = self._store.get(key)
        if entry is None:
            return CacheResult(value=None, status="MISS")
        value, expires_at = entry
        if self._time_provider() >= expires_at:
            del self._store[key]
            return CacheResult(value=None, status="MISS")
        return CacheResult(value=value, status="HIT")

    def set(self, key: str, value: Decimal, ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS) -> None:
        expires_at = self._time_provider() + ttl_seconds
        self._store[key] = (value, expires_at)

    def clear(self) -> None:
        self._store.clear()
