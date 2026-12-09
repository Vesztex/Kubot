from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Callable, Hashable, Iterable

@dataclass(frozen=True, slots=True)
class MemoryReference:
    key: Hashable
    last_referenced_at: float | None = None
    label: str = ""


@dataclass(frozen=True, slots=True)
class GovernorDecision:
    allowed: bool
    reason: str
    memory_label: str = ""


@dataclass(frozen=True, slots=True)
class GovernorConfig:
    channel_cooldown_seconds: float = 30.0
    global_cooldown_seconds: float = 5.0
    channel_rate_limit: int = 4
    channel_rate_window_seconds: float = 300.0
    global_rate_limit: int = 20
    global_rate_window_seconds: float = 300.0
    react_cooldown_seconds: float = 10.0
    react_rate_limit: int = 4
    react_rate_window_seconds: float = 300.0

    def __post_init__(self) -> None:
        numeric = (
            self.channel_cooldown_seconds,
            self.global_cooldown_seconds,
            self.channel_rate_window_seconds,
            self.global_rate_window_seconds,
            self.react_cooldown_seconds,
            self.react_rate_window_seconds,
        )
        if any(value < 0 for value in numeric):
            raise ValueError("governor durations cannot be negative")
        if (
            self.channel_rate_limit < 1
            or self.global_rate_limit < 1
            or self.react_rate_limit < 1
        ):
            raise ValueError("rate limits must be at least 1")


class RateGovernor:
    """Deterministic, in-memory hard gates applied before a visible reply."""

    def __init__(
        self,
        config: GovernorConfig | None = None,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config or GovernorConfig()
        self._clock = clock
        self._global_replies: deque[float] = deque()
        self._channel_replies: dict[Hashable, deque[float]] = defaultdict(deque)
        self._channel_reacts: dict[Hashable, deque[float]] = defaultdict(deque)

    def check(
        self,
        channel_id: Hashable,
        memories: Iterable[MemoryReference] = (),
        *,
        now: float | None = None,
    ) -> GovernorDecision:
        current = self._clock() if now is None else now
        self._prune(current)

        if self._global_replies:
            age = current - self._global_replies[-1]
            if age < self.config.global_cooldown_seconds:
                return GovernorDecision(False, "global_cooldown")

        channel = self._channel_replies[channel_id]
        if channel:
            age = current - channel[-1]
            if age < self.config.channel_cooldown_seconds:
                return GovernorDecision(False, "channel_cooldown")

        if len(self._global_replies) >= self.config.global_rate_limit:
            return GovernorDecision(False, "global_rate_limit")
        if len(channel) >= self.config.channel_rate_limit:
            return GovernorDecision(False, "channel_rate_limit")

        return GovernorDecision(True, "allowed")

    def seconds_since_channel_reply(
        self,
        channel_id: Hashable,
        *,
        now: float | None = None,
    ) -> float | None:
        current = self._clock() if now is None else now
        self._prune(current)
        channel = self._channel_replies.get(channel_id)
        if not channel:
            return None
        return current - channel[-1]

    def record_reply(
        self,
        channel_id: Hashable,
        memories: Iterable[MemoryReference] = (),
        *,
        now: float | None = None,
    ) -> None:
        current = self._clock() if now is None else now
        self._prune(current)
        self._global_replies.append(current)
        self._channel_replies[channel_id].append(current)

    def acquire(
        self,
        channel_id: Hashable,
        memories: Iterable[MemoryReference] = (),
        *,
        now: float | None = None,
    ) -> GovernorDecision:
        """Check all gates and record the reply only when allowed."""
        current = self._clock() if now is None else now
        materialized = tuple(memories)
        decision = self.check(channel_id, materialized, now=current)
        if decision.allowed:
            self.record_reply(channel_id, materialized, now=current)
        return decision

    def check_react(
        self,
        channel_id: Hashable,
        *,
        now: float | None = None,
    ) -> GovernorDecision:
        """Emoji reactions use their own cooldown and do not spend speech slots."""
        current = self._clock() if now is None else now
        self._prune(current)
        channel = self._channel_reacts[channel_id]
        if channel and current - channel[-1] < self.config.react_cooldown_seconds:
            return GovernorDecision(False, "react_cooldown")
        if len(channel) >= self.config.react_rate_limit:
            return GovernorDecision(False, "react_rate_limit")
        return GovernorDecision(True, "allowed")

    def acquire_react(
        self,
        channel_id: Hashable,
        *,
        now: float | None = None,
    ) -> GovernorDecision:
        current = self._clock() if now is None else now
        decision = self.check_react(channel_id, now=current)
        if decision.allowed:
            self._channel_reacts[channel_id].append(current)
        return decision

    def release_last_react(self, channel_id: Hashable) -> bool:
        """Undo the most recent recorded reaction for this channel, if any."""
        channel = self._channel_reacts.get(channel_id)
        if not channel:
            return False
        channel.pop()
        if not channel:
            self._channel_reacts.pop(channel_id, None)
        return True

    def release_last_reply(self, channel_id: Hashable) -> bool:
        """Undo the most recent recorded reply for this channel, if any."""
        channel = self._channel_replies.get(channel_id)
        if not channel:
            return False
        timestamp = channel.pop()
        if not channel:
            self._channel_replies.pop(channel_id, None)
        if self._global_replies and self._global_replies[-1] == timestamp:
            self._global_replies.pop()
        return True

    def _prune(self, now: float) -> None:
        global_cutoff = now - self.config.global_rate_window_seconds
        while self._global_replies and self._global_replies[0] <= global_cutoff:
            self._global_replies.popleft()

        channel_cutoff = now - self.config.channel_rate_window_seconds
        empty: list[Hashable] = []
        for channel_id, timestamps in self._channel_replies.items():
            while timestamps and timestamps[0] <= channel_cutoff:
                timestamps.popleft()
            if not timestamps:
                empty.append(channel_id)
        for channel_id in empty:
            self._channel_replies.pop(channel_id, None)

        react_cutoff = now - self.config.react_rate_window_seconds
        empty_reacts: list[Hashable] = []
        for channel_id, timestamps in self._channel_reacts.items():
            while timestamps and timestamps[0] <= react_cutoff:
                timestamps.popleft()
            if not timestamps:
                empty_reacts.append(channel_id)
        for channel_id in empty_reacts:
            self._channel_reacts.pop(channel_id, None)
