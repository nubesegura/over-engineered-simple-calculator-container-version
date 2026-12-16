from decimal import Decimal
from unittest.mock import MagicMock

import redis

from calculator_core.adapters.outbound.redis_cache import RedisCalculationCache


def test_redis_cache_get_hit() -> None:
    mock_client = MagicMock()
    mock_client.get.return_value = b"42.5"

    cache = RedisCalculationCache(client=mock_client)
    result = cache.get("calc:global:add:40:2.5")

    assert result.status == "HIT"
    assert result.value == Decimal("42.5")
    mock_client.get.assert_called_once_with("calc:global:add:40:2.5")


def test_redis_cache_get_miss() -> None:
    mock_client = MagicMock()
    mock_client.get.return_value = None

    cache = RedisCalculationCache(client=mock_client)
    result = cache.get("calc:global:add:1:1")

    assert result.status == "MISS"
    assert result.value is None


def test_redis_cache_get_fail_open_on_connection_error() -> None:
    mock_client = MagicMock()
    mock_client.get.side_effect = redis.ConnectionError("Connection refused")

    cache = RedisCalculationCache(client=mock_client)
    result = cache.get("calc:global:add:1:1")

    assert result.status == "BYPASS"
    assert result.value is None


def test_redis_cache_get_fail_open_on_timeout() -> None:
    mock_client = MagicMock()
    mock_client.get.side_effect = TimeoutError("Socket timeout")

    cache = RedisCalculationCache(client=mock_client)
    result = cache.get("calc:global:add:1:1")

    assert result.status == "BYPASS"
    assert result.value is None


def test_redis_cache_get_invalid_decimal() -> None:
    mock_client = MagicMock()
    mock_client.get.return_value = b"not_a_number"

    cache = RedisCalculationCache(client=mock_client)
    result = cache.get("calc:global:add:1:1")

    assert result.status == "BYPASS"
    assert result.value is None


def test_redis_cache_set_success() -> None:
    mock_client = MagicMock()

    cache = RedisCalculationCache(client=mock_client)
    cache.set("calc:global:add:2:2", Decimal("4"), ttl_seconds=3600)

    mock_client.set.assert_called_once_with(name="calc:global:add:2:2", value="4", ex=3600)


def test_redis_cache_set_fail_open() -> None:
    mock_client = MagicMock()
    mock_client.set.side_effect = redis.RedisError("Server OOM")

    cache = RedisCalculationCache(client=mock_client)
    # Should not raise exception
    cache.set("calc:global:add:2:2", Decimal("4"), ttl_seconds=3600)


def test_redis_cache_close() -> None:
    mock_client = MagicMock()
    cache = RedisCalculationCache(client=mock_client)
    cache.close()
    mock_client.close.assert_called_once()


def test_real_pool_creates_connections_with_and_without_tls() -> None:
    # Regression: ConnectionPool(ssl=True) raised TypeError when building a connection;
    # fail-open would hide it, so build the connection directly.
    for use_tls, expected in ((True, redis.SSLConnection), (False, redis.Connection)):
        cache = RedisCalculationCache(host="127.0.0.1", port=1, ssl=use_tls)
        connection = cache._client.connection_pool.make_connection()
        assert type(connection) is expected
