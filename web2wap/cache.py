"""Thread-safe in-memory LRU + TTL cache, token store, and rate limiter."""

from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
from collections import OrderedDict, deque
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
    """Maps long URLs to short collision-safe 8-char URL-safe tokens."""

    def __init__(self, max_size: int = 4096) -> None:
        self._max_size = max(64, max_size)
        self._key = secrets.token_bytes(16)
        self._by_token: OrderedDict[str, str] = OrderedDict()
        self._by_url: dict[str, str] = {}
        self._lock = threading.Lock()

    def _hash_token(self, url: str, salt: int = 0) -> str:
        payload = url.encode("utf-8") if salt == 0 else f"{salt}:{url}".encode("utf-8")
        digest = hashlib.blake2b(payload, digest_size=6, key=self._key).digest()
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

    def shorten(self, url: str) -> str:
        with self._lock:
            existing = self._by_url.get(url)
            if existing is not None and self._by_token.get(existing) == url:
                self._by_token.move_to_end(existing)
                return existing

            salt = 0
            while True:
                token = self._hash_token(url, salt)
                current = self._by_token.get(token)
                if current is None or current == url:
                    break
                salt += 1

            self._by_token[token] = url
            self._by_url[url] = token
            self._by_token.move_to_end(token)
            while len(self._by_token) > self._max_size:
                evicted_tok, evicted_url = self._by_token.popitem(last=False)
                if self._by_url.get(evicted_url) == evicted_tok:
                    self._by_url.pop(evicted_url, None)
            return token

    def resolve(self, token: str) -> str | None:
        with self._lock:
            url = self._by_token.get(token)
            if url is not None:
                self._by_token.move_to_end(token)
            return url


class RateLimiter:
    """Thread-safe per-client sliding-window rate limiter (requests per 60s)."""

    def __init__(self, max_per_min: int = 60, max_clients: int = 1024) -> None:
        self._limit = max_per_min
        self._max_clients = max(64, max_clients)
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, client_key: str) -> bool:
        if self._limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            bucket = self._buckets.get(client_key)
            if bucket is None:
                bucket = deque()
                self._buckets[client_key] = bucket
            else:
                self._buckets.move_to_end(client_key)
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self._limit:
                return False
            bucket.append(now)
            while len(self._buckets) > self._max_clients:
                self._buckets.popitem(last=False)
            return True
