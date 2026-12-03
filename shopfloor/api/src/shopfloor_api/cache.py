"""Small in-process LRU cache with a TTL, used for product reads."""

import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CacheHit[V]:
    value: V


@dataclass(slots=True)
class _Entry[V]:
    value: V
    expires_at: float


class TTLCache[V]:
    """LRU cache bounded by ``max_items``; ``max_items == 0`` means unbounded.

    Expired entries are dropped lazily, when their key is read again.
    """

    def __init__(
        self,
        max_items: int,
        ttl_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_items < 0:
            raise ValueError("max_items must be >= 0")
        self._max_items = max_items
        self._ttl = ttl_seconds
        self._clock = clock
        self._data: OrderedDict[str, _Entry[V]] = OrderedDict()

    def get(self, key: str) -> CacheHit[V] | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        if entry.expires_at <= self._clock():
            del self._data[key]
            return None
        self._data.move_to_end(key)
        return CacheHit(entry.value)

    def set(self, key: str, value: V) -> None:
        self._data[key] = _Entry(value, self._clock() + self._ttl)
        self._data.move_to_end(key)
        if self._max_items:
            while len(self._data) > self._max_items:
                self._data.popitem(last=False)

    def __len__(self) -> int:
        return len(self._data)
