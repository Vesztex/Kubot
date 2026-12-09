"""Typed records used by the persistent-memory subsystem."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

KNOWN_PENDING_SOURCES = frozenset(
    {
        "reflection",
        "active_learning",
        "teaching",
        "memory_revise",
        "memory_correct",
    }
)


def resolve_pending_source(
    *,
    stored: str | None = None,
    memory_type: str = "",
    payload: Mapping[str, Any] | None = None,
    correction_of_id: int | None = None,
) -> str:
    """Canonical origin for a pending row, including legacy inference."""
    text = str(stored or "").strip()
    if text in KNOWN_PENDING_SOURCES:
        return text
    payload_source = str((payload or {}).get("source") or "").strip()
    if payload_source in KNOWN_PENDING_SOURCES:
        return payload_source
    if correction_of_id is not None:
        return "memory_revise"
    if memory_type in {"meme", "meme_alt_version"}:
        return "reflection"
    if text:
        return text
    return "unknown"


@dataclass(frozen=True)
class MemberProfile:
    id: int
    guild_id: int
    user_id: int
    display_name: str
    content: str
    version: int
    status: str
    created_at: datetime


@dataclass(frozen=True)
class Relationship:
    id: int
    guild_id: int
    source_user_id: int
    target_user_id: int
    content: str
    version: int
    status: str
    created_at: datetime


@dataclass(frozen=True)
class Meme:
    id: int
    guild_id: int
    term: str
    meaning: str
    confidence: str
    version: int
    status: str
    created_at: datetime


@dataclass(frozen=True)
class MemeAltVersion:
    id: int
    meme_id: int
    term: str
    meaning: str
    is_conflicting: bool
    status: str
    created_at: datetime


@dataclass(frozen=True)
class Event:
    id: int
    guild_id: int
    title: str
    content: str
    occurred_at: datetime
    version: int
    status: str
    created_at: datetime


@dataclass(frozen=True)
class PendingMemory:
    id: int
    guild_id: int
    memory_type: str
    payload: dict[str, Any]
    correction_of_id: int | None
    status: str
    created_at: datetime
    expires_at: datetime | None
    resolved_at: datetime | None
    proposed_by_user_id: int | None = None
    channel_id: int | None = None
    origin_message_id: int | None = None
    confirmation_message_id: int | None = None
    source: str | None = None


@dataclass(frozen=True)
class OwnedMemorySummary:
    memory_type: str
    record_id: int
    identity: str
    content: str
    version_count: int


@dataclass(frozen=True)
class MemeResult:
    meme: Meme
    variants: tuple[MemeAltVersion, ...]


@dataclass(frozen=True)
class MemoryContext:
    profiles: tuple[MemberProfile, ...]
    relationships: tuple[Relationship, ...]
    memes: tuple[MemeResult, ...]
    events: tuple[Event, ...] = ()
