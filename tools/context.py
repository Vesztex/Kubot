"""Trusted execution context supplied by the Discord event, never by the model."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class DiscordToolContext:
    guild: Any
    channel: Any
    requester: Any
    message_id: int | None = None
    activity_store: Any = None
