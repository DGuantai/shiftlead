from shopfloor_api.cache import TTLCache


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_hit_and_miss():
    cache = TTLCache[str](10, 60)
    assert cache.get("a") is None
    cache.set("a", "x")
    hit = cache.get("a")
    assert hit is not None
    assert hit.value == "x"


def test_cached_none_is_a_hit():
    cache = TTLCache[str | None](10, 60)
    cache.set("missing-sku", None)
    hit = cache.get("missing-sku")
    assert hit is not None
    assert hit.value is None


def test_bounded_cache_evicts_least_recently_used():
    cache = TTLCache[int](3, 60)
    for i, key in enumerate("abc"):
        cache.set(key, i)
    cache.get("a")  # a is now most recently used
    cache.set("d", 3)
    assert len(cache) == 3
    assert cache.get("b") is None
    assert cache.get("a") is not None


def test_zero_means_unbounded():
    cache = TTLCache[int](0, 60)
    for i in range(5000):
        cache.set(f"k{i}", i)
    assert len(cache) == 5000


def test_entries_expire_lazily():
    clock = FakeClock()
    cache = TTLCache[int](10, 60, clock=clock)
    cache.set("a", 1)
    cache.set("b", 2)
    clock.now += 61
    assert len(cache) == 2  # nothing is swept in the background
    assert cache.get("a") is None
    assert len(cache) == 1
