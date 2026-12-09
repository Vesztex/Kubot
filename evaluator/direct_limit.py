"""Admission limits for mentions and DMs, before any reply work starts."""

from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
from collections import deque
from collections.abc import Callable
from typing import Any


def _fingerprint(message: Any, bot_id: Any, aliases: tuple[str, ...]) -> str:
    text = unicodedata.normalize("NFKC", getattr(message, "content", "") or "")
    if bot_id is not None:
        text = re.sub(rf"<@!?{re.escape(str(bot_id))}>", "", text)
    for alias in sorted(set(aliases), key=len, reverse=True):
        if alias:
            text = re.sub(
                rf"(?<!\w)@?{re.escape(alias)}(?!\w)",
                "",
                text,
                flags=re.IGNORECASE,
            )
    # Ignore punctuation, whitespace and invisible characters used to vary a
    # repeated ping. Keep other mention IDs and emoji as meaningful content.
    text = "".join(
        char for char in text.casefold() if unicodedata.category(char)[0] not in "PZC"
    )
    media = [
        (
            kind,
            str(
                getattr(item, "id", None)
                or getattr(item, "url", None)
                or getattr(item, "filename", "")
            ),
        )
        for kind in ("attachments", "stickers")
        for item in (getattr(message, kind, None) or ())
    ]
    # The same short question can legitimately refer to two different messages.
    reference = getattr(getattr(message, "reference", None), "message_id", None)
    payload = json.dumps((text, sorted(media), reference), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class DirectReplyLimiter:
    """Atomic on the event loop: rejected attempts never extend the window.

    User quotas span channels; duplicate detection and aggregate quotas are
    channel scoped. State expires naturally and is intentionally not persisted.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._recent: deque[tuple[float, Any, Any, str]] = deque()

    def check_and_record(
        self,
        message: Any,
        *,
        bot_id: Any = None,
        aliases: tuple[str, ...] = (),
    ) -> str | None:
        now = self._clock()
        while self._recent and self._recent[0][0] <= now - 30.0:
            self._recent.popleft()
        channel = getattr(getattr(message, "channel", None), "id", None)
        author = getattr(getattr(message, "author", None), "id", None)
        fingerprint = _fingerprint(message, bot_id, aliases)
        user_count = channel_count = 0
        for timestamp, old_channel, old_author, old_fingerprint in self._recent:
            if old_channel == channel and old_fingerprint == fingerprint:
                return "direct_duplicate"
            if timestamp > now - 15.0:
                user_count += old_author == author
                channel_count += old_channel == channel
        if user_count >= 3:
            return "direct_user_rate_limit"
        if channel_count >= 6:
            return "direct_channel_rate_limit"
        self._recent.append((now, channel, author, fingerprint))
        return None
