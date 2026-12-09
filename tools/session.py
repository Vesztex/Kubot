"""Short-lived per-channel tool episode ledger."""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from threading import Lock
from typing import Any


@dataclass(frozen=True)
class ToolEpisode:
    id: str
    guild_id: int | None
    channel_id: int | None
    tool: str
    args_summary: str
    result_summary: str
    ts: float
    source: str = "reply"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ToolEpisodeStore:
    ttl_seconds: int = 600
    max_per_channel: int = 40
    _items: dict[tuple[int | None, int | None], list[ToolEpisode]] = field(
        default_factory=dict
    )
    _lock: Lock = field(default_factory=Lock, repr=False)

    def _key(
        self, guild_id: int | None, channel_id: int | None
    ) -> tuple[int | None, int | None]:
        return (guild_id, channel_id)

    def _purge_locked(
        self, key: tuple[int | None, int | None], *, now: float | None = None
    ) -> None:
        cutoff = (now if now is not None else time.time()) - self.ttl_seconds
        items = self._items.get(key) or []
        kept = [item for item in items if item.ts >= cutoff]
        if kept:
            self._items[key] = kept[-self.max_per_channel :]
        else:
            self._items.pop(key, None)

    def add(
        self,
        *,
        guild_id: int | None,
        channel_id: int | None,
        tool: str,
        args_summary: str,
        result_summary: str,
        source: str = "reply",
        ts: float | None = None,
    ) -> ToolEpisode:
        episode = ToolEpisode(
            id=f"ep_{uuid.uuid4().hex[:10]}",
            guild_id=guild_id,
            channel_id=channel_id,
            tool=tool,
            args_summary=args_summary[:240],
            result_summary=result_summary[:400],
            ts=ts if ts is not None else time.time(),
            source=source,
        )
        key = self._key(guild_id, channel_id)
        with self._lock:
            self._purge_locked(key, now=episode.ts)
            bucket = self._items.setdefault(key, [])
            bucket.append(episode)
            self._items[key] = bucket[-self.max_per_channel :]
        return episode

    def list_channel(
        self,
        guild_id: int | None,
        channel_id: int | None,
        *,
        limit: int = 20,
    ) -> list[ToolEpisode]:
        key = self._key(guild_id, channel_id)
        with self._lock:
            self._purge_locked(key)
            items = list(self._items.get(key) or [])
        return list(reversed(items[-limit:]))

    def prune_expired(self) -> int:
        with self._lock:
            now = time.time()
            before = sum(len(items) for items in self._items.values())
            for key in list(self._items):
                self._purge_locked(key, now=now)
            return before - sum(len(items) for items in self._items.values())

    def list_recent(self, *, limit: int = 40) -> list[ToolEpisode]:
        with self._lock:
            now = time.time()
            for key in list(self._items):
                self._purge_locked(key, now=now)
            all_items = [item for bucket in self._items.values() for item in bucket]
        all_items.sort(key=lambda item: item.ts, reverse=True)
        return all_items[:limit]

    def get(self, episode_id: str) -> ToolEpisode | None:
        with self._lock:
            now = time.time()
            for key in list(self._items):
                self._purge_locked(key, now=now)
            for bucket in self._items.values():
                for item in bucket:
                    if item.id == episode_id:
                        return item
        return None

    def compact_ledger(
        self,
        guild_id: int | None,
        channel_id: int | None,
        *,
        limit: int = 8,
    ) -> str:
        items = self.list_channel(guild_id, channel_id, limit=limit)
        if not items:
            return ""
        now = time.time()
        lines = ["[tool_episodes]"]
        for item in items:
            age_m = max(0, int((now - item.ts) / 60))
            lines.append(
                f"- {item.id} t=-{age_m}m tool={item.tool} "
                f"args={item.args_summary!r} summary={item.result_summary!r}"
            )
        return "\n".join(lines)
