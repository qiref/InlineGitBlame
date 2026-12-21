"""Thread-safe bounded LRU + TTL cache."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Generic, Hashable, Optional, Tuple, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")

_MISSING = object()


class TTLLRUCache(Generic[K, V]):
    """A thread-safe LRU cache where entries expire after a TTL."""

    def __init__(self, max_size: int = 512, default_ttl: float = 30.0) -> None:
        if max_size < 1:
            raise ValueError("max_size must be >= 1")
        if default_ttl <= 0:
            raise ValueError("default_ttl must be > 0")
        self._max_size = max_size
        self._default_ttl = float(default_ttl)
        self._lock = threading.RLock()
        self._data: OrderedDict[K, Tuple[float, V]] = OrderedDict()

    def get(self, key: K, default: Any = None) -> Any:
        found, value = self.lookup(key)
        return value if found else default

    def lookup(self, key: K) -> Tuple[bool, Any]:
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key, _MISSING)
            if entry is _MISSING:
                return False, None
            expires_at, value = entry
            if now >= expires_at:
                del self._data[key]
                return False, None
            self._data.move_to_end(key)
            return True, value

    def set(self, key: K, value: V, ttl: Optional[float] = None) -> None:
        effective_ttl = self._default_ttl if ttl is None else float(ttl)
        if effective_ttl <= 0:
            return
        expires_at = time.monotonic() + effective_ttl
        with self._lock:
            self._data[key] = (expires_at, value)
            self._data.move_to_end(key)
            while len(self._data) > self._max_size:
                self._data.popitem(last=False)

    def delete(self, key: K) -> bool:
        with self._lock:
            return self._data.pop(key, _MISSING) is not _MISSING

    def delete_where(self, predicate: Callable[[K], bool]) -> int:
        removed = 0
        with self._lock:
            keys_to_remove = [k for k in self._data.keys() if predicate(k)]
            for key in keys_to_remove:
                del self._data[key]
                removed += 1
        return removed

    def prune_expired(self) -> int:
        now = time.monotonic()
        removed = 0
        with self._lock:
            expired = [k for k, (exp, _) in self._data.items() if now >= exp]
            for key in expired:
                del self._data[key]
                removed += 1
        return removed

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)
