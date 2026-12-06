"""Thread-safe in-memory LRU + TTL cache for converted pages and short tokens."""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CachedEntry:
    value: Any
    expires_at: float


class TTLCache:
    """Small thread-safe LRU cache with per-entry expiry."""

    def __init__(self, max_size: int = 128, ttl: int = 300) -> None:
        self._max_size = max(1, max_size)
        self._ttl = max(1, ttl)
        self._data: OrderedDict[str, CachedEntry] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> Any | None:
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            if entry.expires_at < now:
                self._data.pop(key, None)
                return None
            self._data.move_to_end(key)
            return entry.value

    def set(self, key: str, value: Any) -> None:
        expires = time.monotonic() + self._ttl
        with self._lock:
            self._data[key] = CachedEntry(value=value, expires_at=expires)
            self._data.move_to_end(key)
            while len(self._data) > self._max_size:
                self._data.popitem(last=False)


class TokenStore:
    """Maps long URLs to short 8-char tokens so WML decks stay tiny."""

    def __init__(self, max_size: int = 4096) -> None:
        self._max_size = max(64, max_size)
        self._by_token: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.Lock()

    def shorten(self, url: str) -> str:
        token = hashlib.blake2b(url.encode("utf-8"), digest_size=4).hexdigest()
        with self._lock:
            self._by_token[token] = url
            self._by_token.move_to_end(token)
            while len(self._by_token) > self._max_size:
                self._by_token.popitem(last=False)
        return token

    def resolve(self, token: str) -> str | None:
        with self._lock:
            url = self._by_token.get(token)
            if url is not None:
                self._by_token.move_to_end(token)
            return url
