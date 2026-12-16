import logging
from decimal import Decimal, InvalidOperation
from typing import Any

import redis

from calculator_core.application.ports.cache import (
    DEFAULT_CACHE_TTL_SECONDS,
    CacheResult,
    CalculationCache,
)

logger = logging.getLogger(__name__)

DEFAULT_SOCKET_TIMEOUT_SECONDS = 0.2


class RedisCalculationCache(CalculationCache):
    """Redis-backed calculation cache with connection pooling and fail-open resilience.

    Strict socket timeouts (<= 200 ms) guarantee that Redis degradation does not block
    client arithmetic operations. Failures are logged at WARNING without sensitive data.
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 6379,
        ssl: bool = True,
        socket_timeout: float = DEFAULT_SOCKET_TIMEOUT_SECONDS,
        client: Any | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._ssl = ssl
        self._socket_timeout = socket_timeout
        if client is not None:
            self._client = client
        else:
            pool = redis.ConnectionPool(
                connection_class=redis.SSLConnection if ssl else redis.Connection,
                host=host,
                port=port,
                socket_timeout=socket_timeout,
                socket_connect_timeout=socket_timeout,
                decode_responses=False,
            )
            self._client = redis.Redis(connection_pool=pool)

    def get(self, key: str) -> CacheResult:
        try:
            raw = self._client.get(key)
            if raw is None:
                return CacheResult(value=None, status="MISS")
            text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
            return CacheResult(value=Decimal(text), status="HIT")
        except InvalidOperation as error:
            logger.warning("Cached value for key '%s' is not Decimal: %s", key, error)
            return CacheResult(value=None, status="BYPASS")
        except Exception as error:  # fail-open: a cache problem must never fail a calculation
            logger.warning("Redis cache get error for key '%s': %s", key, error)
            return CacheResult(value=None, status="BYPASS")

    def set(self, key: str, value: Decimal, ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS) -> None:
        try:
            payload = format(value, "f")
            self._client.set(name=key, value=payload, ex=ttl_seconds)
        except Exception as error:  # fail-open
            logger.warning("Redis cache set error for key '%s': %s", key, error)

    def close(self) -> None:
        try:
            self._client.close()
        except Exception as error:
            logger.debug("Error closing Redis client: %s", error)
