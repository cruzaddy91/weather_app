"""A small TTL cache with an injectable clock.

Two lifetimes matter here. A location's coordinates and its weather.gov grid point and station
list almost never change, so they cache for 30 days. Forecasts and observations refresh about
hourly upstream, so they cache for 15 minutes. Caching the slow-changing lookups is the biggest
single speedup: a repeat request skips three of the five upstream calls.

In-memory per process. On Lambda that means per warm container, which is enough for one user and
a portfolio; a shared store (DynamoDB) can replace it behind the same get/set interface.
"""

import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

DAY = 24 * 60 * 60
LOCATION_TTL = 30 * DAY
FORECAST_TTL = 15 * 60


class TTLCache:
    def __init__(self, max_items: int = 512, clock: Callable[[], float] = time.monotonic):
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._max = max_items
        self._clock = clock

    def get(self, key: str) -> Any | None:
        hit = self._data.get(key)
        if hit is None:
            return None
        expires, value = hit
        if self._clock() >= expires:
            del self._data[key]
            return None
        self._data.move_to_end(key)  # least recently used is evicted first
        return value

    def set(self, key: str, value: Any, ttl: float) -> None:
        self._data[key] = (self._clock() + ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self._max:
            self._data.popitem(last=False)

    def __len__(self) -> int:
        return len(self._data)
