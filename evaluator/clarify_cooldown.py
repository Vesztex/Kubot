"""In-memory cooldown so ask_clarify does not repeat the same unknown term."""

from __future__ import annotations

import re
import time
from typing import Callable, Hashable, Iterable

# Prefer an explicit marker from the evaluator reason, e.g. unknown:「紙上談兵」
_UNKNOWN_QUOTED = re.compile(
    r"unknown\s*[:：]\s*[「『\"'](.+?)[」』\"']", re.IGNORECASE
)
_UNKNOWN_BARE = re.compile(r"unknown\s*[:：]\s*(\S{1,40})", re.IGNORECASE)


class ClarifyCooldown:
    """Guild-scoped term cooldown for autonomous ask_clarify."""

    def __init__(
        self,
        cooldown_seconds: float = 3600.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if cooldown_seconds <= 0:
            raise ValueError("cooldown_seconds must be positive")
        self.cooldown_seconds = cooldown_seconds
        self._clock = clock
        self._entries: dict[tuple[Hashable, str], float] = {}

    def normalize_term(self, term: str) -> str:
        return (term or "").strip().casefold()

    def is_cooling(self, guild_id: Hashable, term: str) -> bool:
        key = self._key(guild_id, term)
        if key is None:
            return False
        last = self._entries.get(key)
        if last is None:
            return False
        if self._clock() - last >= self.cooldown_seconds:
            self._entries.pop(key, None)
            return False
        return True

    def any_cooling(self, guild_id: Hashable, terms: Iterable[str]) -> bool:
        return any(self.is_cooling(guild_id, term) for term in terms)

    def mark(self, guild_id: Hashable, term: str) -> None:
        key = self._key(guild_id, term)
        if key is None:
            return
        self._entries[key] = self._clock()

    def mark_many(self, guild_id: Hashable, terms: Iterable[str]) -> None:
        now = self._clock()
        for term in terms:
            key = self._key(guild_id, term)
            if key is not None:
                self._entries[key] = now

    def clear(self) -> None:
        self._entries.clear()

    def prune_expired(self, *, now: float | None = None) -> int:
        current = self._clock() if now is None else now
        expired = [
            key
            for key, last in self._entries.items()
            if current - last >= self.cooldown_seconds
        ]
        for key in expired:
            self._entries.pop(key, None)
        return len(expired)

    def _key(self, guild_id: Hashable, term: str) -> tuple[Hashable, str] | None:
        normalized = self.normalize_term(term)
        if not normalized:
            return None
        return (guild_id, normalized)


def extract_clarify_terms_from_reason(reason: str) -> tuple[str, ...]:
    """Pull unknown-term markers out of an evaluator reason string."""
    text = (reason or "").strip()
    if not text:
        return ()
    found: list[str] = []
    seen: set[str] = set()
    for match in _UNKNOWN_QUOTED.finditer(text):
        term = match.group(1).strip()
        key = term.casefold()
        if term and key not in seen:
            seen.add(key)
            found.append(term)
    if found:
        return tuple(found)
    for match in _UNKNOWN_BARE.finditer(text):
        term = match.group(1).strip("「」『』\"'")
        key = term.casefold()
        if term and key not in seen:
            seen.add(key)
            found.append(term)
    return tuple(found)


def fallback_clarify_key(reason: str) -> str:
    """Stable key when the model omits an unknown: marker."""
    cleaned = re.sub(r"\s+", " ", (reason or "").strip()).casefold()
    if not cleaned:
        return "ask_clarify"
    return cleaned[:48]
