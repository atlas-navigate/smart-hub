"""Simple in-memory stale-while-error cache."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from smart_hub.time_utils import UTC


@dataclass(slots=True)
class CacheEntry:
    value: Any
    expires_at: datetime


class AsyncTTLCache:
    def __init__(self) -> None:
        self._entries: dict[str, CacheEntry] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def get_or_load(
        self,
        key: str,
        ttl: timedelta,
        loader: Callable[[], Awaitable[Any]],
    ) -> Any:
        now = datetime.now(UTC)
        entry = self._entries.get(key)
        if entry and entry.expires_at > now:
            return entry.value

        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            now = datetime.now(UTC)
            entry = self._entries.get(key)
            if entry and entry.expires_at > now:
                return entry.value
            try:
                value = await loader()
            except Exception:
                if entry:
                    return (
                        {**entry.value, "stale": True}
                        if isinstance(entry.value, dict)
                        else entry.value
                    )
                raise
            self._entries[key] = CacheEntry(value=value, expires_at=now + ttl)
            return value

    def clear(self) -> None:
        self._entries.clear()
