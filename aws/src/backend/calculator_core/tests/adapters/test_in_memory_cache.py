from decimal import Decimal

from calculator_core.adapters.outbound.in_memory_cache import InMemoryCalculationCache
from calculator_core.application.ports.cache import format_cache_key, normalize_operand


def test_normalize_operand() -> None:
    assert normalize_operand(Decimal("2.0")) == "2"
    assert normalize_operand(Decimal("2.00")) == "2"
    assert normalize_operand(Decimal("2")) == "2"
    assert normalize_operand(Decimal("2.50")) == "2.5"
    assert normalize_operand(Decimal("0.0")) == "0"
    assert normalize_operand(Decimal("-0.0")) == "0"
    assert normalize_operand(Decimal("100.000")) == "100"
    assert normalize_operand(Decimal("0.00120")) == "0.0012"


def test_format_cache_key() -> None:
    assert format_cache_key("add", Decimal("2.0"), Decimal("3.00")) == "calc:global:add:2:3"
    assert format_cache_key("ADD ", Decimal("2"), Decimal("3")) == "calc:global:add:2:3"
    assert format_cache_key("div", Decimal("10.50"), Decimal("2.5")) == "calc:global:div:10.5:2.5"


def test_in_memory_cache_miss() -> None:
    cache = InMemoryCalculationCache()
    result = cache.get("calc:global:add:1:1")
    assert result.status == "MISS"
    assert result.value is None


def test_in_memory_cache_hit_and_ttl() -> None:
    current_time = 1000.0

    def fake_time() -> float:
        return current_time

    cache = InMemoryCalculationCache(time_provider=fake_time)
    key = "calc:global:add:2:2"

    cache.set(key, Decimal("4"), ttl_seconds=60)
    hit = cache.get(key)
    assert hit.status == "HIT"
    assert hit.value == Decimal("4")

    # Advance time past TTL (60s)
    current_time = 1061.0
    miss = cache.get(key)
    assert miss.status == "MISS"
    assert miss.value is None


def test_in_memory_cache_clear() -> None:
    cache = InMemoryCalculationCache()
    cache.set("key1", Decimal("10"), ttl_seconds=60)
    assert cache.get("key1").status == "HIT"
    cache.clear()
    assert cache.get("key1").status == "MISS"
