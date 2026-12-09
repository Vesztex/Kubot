"""Last Discord TYPING_START per channel member. Indicators expire ~10s."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from typing import Hashable


ChannelId = Hashable
UserId = Hashable
DEFAULT_TYPING_TTL_SECONDS = 10.0


class TypingTracker:
    """In-memory typing presence with Discord's ~10s indicator TTL."""

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_TYPING_TTL_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._last: dict[tuple[ChannelId, UserId], float] = {}

    def note(self, channel_id: ChannelId, user_id: UserId) -> None:
        self._last[(channel_id, user_id)] = self._clock()

    def clear(
        self,
        channel_id: ChannelId | None = None,
        user_id: UserId | None = None,
    ) -> None:
        if channel_id is None:
            self._last.clear()
            return
        if user_id is None:
            stale = [key for key in self._last if key[0] == channel_id]
            for key in stale:
                self._last.pop(key, None)
            return
        self._last.pop((channel_id, user_id), None)

    def is_active(
        self,
        channel_id: ChannelId,
        user_id: UserId,
        *,
        now: float | None = None,
    ) -> bool:
        timestamp = self._last.get((channel_id, user_id))
        if timestamp is None:
            return False
        current = self._clock() if now is None else now
        if current - timestamp >= self.ttl_seconds:
            self._last.pop((channel_id, user_id), None)
            return False
        return True

    def any_active(
        self,
        channel_id: ChannelId,
        user_ids: Iterable[UserId],
        *,
        ignore: Iterable[UserId] = (),
        now: float | None = None,
    ) -> bool:
        skipped = set(ignore)
        return any(
            user_id is not None
            and user_id not in skipped
            and self.is_active(channel_id, user_id, now=now)
            for user_id in user_ids
        )

    def prune_expired(self, *, now: float | None = None) -> int:
        current = self._clock() if now is None else now
        expired = [
            key
            for key, timestamp in self._last.items()
            if current - timestamp >= self.ttl_seconds
        ]
        for key in expired:
            self._last.pop(key, None)
        return len(expired)
