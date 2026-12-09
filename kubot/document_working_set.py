"""Ephemeral per-channel document working set with gated prompt injection."""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, replace
from threading import Lock
from typing import Any, Sequence

from kubot.document_extract import ExtractedDocument, format_skipped_label

DEFAULT_MAX_DOCUMENTS = 5
DEFAULT_TTL_SECONDS = 1800.0  # 30 minutes — match channel buffer
MAX_CHARS_PER_TURN = 16_000
PREVIEW_CHARS = 400


@dataclass(frozen=True)
class SelectedDocument:
    document: ExtractedDocument
    reason: str  # current | reply | bot_thread | filename | same_author


@dataclass
class _CachedEntry:
    document: ExtractedDocument
    remembered_at: float
    expires_at: float


class DocumentWorkingSet:
    """RAM-only cache of recently extracted documents, keyed by channel."""

    def __init__(
        self,
        *,
        max_documents: int = DEFAULT_MAX_DOCUMENTS,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_chars_per_turn: int = MAX_CHARS_PER_TURN,
        clock: Any = time.monotonic,
    ) -> None:
        if max_documents < 1:
            raise ValueError("max_documents must be at least 1")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.max_documents = max_documents
        self.ttl_seconds = ttl_seconds
        self.max_chars_per_turn = max_chars_per_turn
        self._clock = clock
        self._lock = Lock()
        self._by_channel: dict[Any, list[_CachedEntry]] = {}
        # channel_id -> bot message_id -> list of cache keys used in that reply
        self._bot_reply_docs: dict[Any, dict[Any, list[str]]] = {}

    @staticmethod
    def cache_key(doc: ExtractedDocument) -> str:
        if doc.source_url:
            return f"{doc.source_message_id}:url:{doc.source_url}"
        return f"{doc.source_message_id}:{doc.filename}"

    def remember(self, channel_id: Any, doc: ExtractedDocument) -> ExtractedDocument:
        """Store an extracted (or skipped) document. Newest wins on overflow."""
        now = self._clock()
        with self._lock:
            self._prune_locked(channel_id, now)
            entries = self._by_channel.setdefault(channel_id, [])
            key = self.cache_key(doc)
            entries[:] = [
                entry
                for entry in entries
                if self.cache_key(entry.document) != key
            ]
            entries.append(
                _CachedEntry(
                    document=doc,
                    remembered_at=now,
                    expires_at=now + self.ttl_seconds,
                )
            )
            while len(entries) > self.max_documents:
                entries.pop(0)
            return doc

    def get(
        self,
        channel_id: Any,
        *,
        source_message_id: Any,
        filename: str,
    ) -> ExtractedDocument | None:
        now = self._clock()
        with self._lock:
            self._prune_locked(channel_id, now)
            key = f"{source_message_id}:{filename}"
            for entry in self._by_channel.get(channel_id, []):
                if self.cache_key(entry.document) == key:
                    return entry.document
            return None

    def get_by_source_url(
        self,
        channel_id: Any,
        *,
        source_message_id: Any,
        source_url: str,
    ) -> ExtractedDocument | None:
        now = self._clock()
        key = f"{source_message_id}:url:{source_url}"
        with self._lock:
            self._prune_locked(channel_id, now)
            for entry in self._by_channel.get(channel_id, []):
                if self.cache_key(entry.document) == key:
                    return entry.document
            return None

    def list_channel(self, channel_id: Any, *, now: float | None = None) -> list[dict[str, Any]]:
        """Console-friendly summaries (no full text)."""
        current = self._clock() if now is None else now
        with self._lock:
            self._prune_locked(channel_id, current)
            rows: list[dict[str, Any]] = []
            for entry in self._by_channel.get(channel_id, []):
                doc = entry.document
                rows.append(
                    {
                        "filename": doc.filename,
                        "author": doc.author_name,
                        "author_id": doc.author_id,
                        "source_message_id": doc.source_message_id,
                        "chars": doc.char_count,
                        "extract_status": doc.extract_status,
                        "skipped_reason": doc.skipped_reason,
                        "truncated": doc.truncated,
                        "ttl_remaining_seconds": max(0.0, entry.expires_at - current),
                        "preview": (doc.text[:PREVIEW_CHARS] if doc.text else ""),
                        "source_url": doc.source_url,
                        "unfurl_method": doc.unfurl_method,
                    }
                )
            return rows

    def mark_used_in_bot_reply(
        self,
        channel_id: Any,
        bot_message_id: Any,
        documents: Sequence[ExtractedDocument | SelectedDocument],
    ) -> None:
        """Record which docs were injected when the bot replied (gate 3)."""
        keys: list[str] = []
        for item in documents:
            doc = item.document if isinstance(item, SelectedDocument) else item
            if doc.ok:
                keys.append(self.cache_key(doc))
        with self._lock:
            by_msg = self._bot_reply_docs.setdefault(channel_id, {})
            by_msg[bot_message_id] = keys
            # Keep a small trail of bot replies per channel.
            while len(by_msg) > 20:
                oldest = next(iter(by_msg))
                by_msg.pop(oldest, None)

    def select_for_turn(
        self,
        channel_id: Any,
        *,
        current_author_id: Any,
        current_text: str = "",
        current_message_id: Any = None,
        current_docs: Sequence[ExtractedDocument] = (),
        reply_message_id: Any = None,
        reply_to_bot: bool = False,
        bot_message_id: Any = None,
        forced_reply: bool = False,
        now: float | None = None,
    ) -> list[SelectedDocument]:
        """Pick documents for this turn. Unrelated chat gets an empty list."""
        current = self._clock() if now is None else now
        with self._lock:
            self._prune_locked(channel_id, current)
            cached = list(self._by_channel.get(channel_id, []))
            bot_docs_map = dict(self._bot_reply_docs.get(channel_id, {}))

        by_key: dict[str, ExtractedDocument] = {}
        for doc in current_docs:
            by_key[self.cache_key(doc)] = doc
        for entry in cached:
            key = self.cache_key(entry.document)
            by_key.setdefault(key, entry.document)

        selected: list[SelectedDocument] = []
        seen: set[str] = set()

        def _add(doc: ExtractedDocument, reason: str) -> None:
            if not doc.ok:
                return
            key = self.cache_key(doc)
            if key in seen:
                return
            seen.add(key)
            selected.append(SelectedDocument(document=doc, reason=reason))

        # Gate 1 — current message attachments
        for doc in current_docs:
            _add(doc, "current")

        # Gate 2 — reply target attachments
        if reply_message_id is not None:
            for doc in by_key.values():
                if doc.source_message_id == reply_message_id:
                    _add(doc, "reply")

        # Gate 3 — continuing a bot thread that used documents
        if reply_to_bot and bot_message_id is not None:
            for key in bot_docs_map.get(bot_message_id, []):
                doc = by_key.get(key)
                if doc is not None:
                    _add(doc, "bot_thread")

        # Gate 4 — filename / stem / URL / host mentioned in current text
        for doc in by_key.values():
            if _document_mentioned(current_text, doc):
                _add(doc, "filename")

        # Gate 5 — forced @bot / DM: only this author's own uploads
        if forced_reply and current_author_id is not None:
            for doc in by_key.values():
                if doc.author_id == current_author_id:
                    _add(doc, "same_author")

        return self._apply_budget(selected)

    def _apply_budget(
        self, selected: Sequence[SelectedDocument]
    ) -> list[SelectedDocument]:
        remaining = self.max_chars_per_turn
        out: list[SelectedDocument] = []
        for item in selected:
            doc = item.document
            if remaining <= 0:
                break
            if doc.char_count <= remaining:
                out.append(item)
                remaining -= doc.char_count
                continue
            clipped = doc.text[:remaining].rstrip() + "\n[truncated …]"
            trimmed = replace(
                doc,
                text=clipped,
                truncated=True,
                char_count=len(clipped),
                extract_status="truncated",
            )
            out.append(SelectedDocument(document=trimmed, reason=item.reason))
            remaining = 0
        return out

    def prune_expired(self) -> int:
        now = self._clock()
        with self._lock:
            before = sum(len(entries) for entries in self._by_channel.values())
            for channel_id in list(self._by_channel):
                self._prune_locked(channel_id, now)
            for channel_id, messages in list(self._bot_reply_docs.items()):
                live = {self.cache_key(entry.document)
                        for entry in self._by_channel.get(channel_id, ())}
                kept = {message_id: [key for key in keys if key in live]
                        for message_id, keys in messages.items()}
                kept = {message_id: keys for message_id, keys in kept.items() if keys}
                if kept:
                    self._bot_reply_docs[channel_id] = kept
                else:
                    self._bot_reply_docs.pop(channel_id, None)
            return before - sum(len(entries) for entries in self._by_channel.values())

    def _prune_locked(self, channel_id: Any, now: float) -> None:
        entries = self._by_channel.get(channel_id)
        if not entries:
            self._by_channel.pop(channel_id, None)
            return
        alive = [entry for entry in entries if entry.expires_at > now]
        if alive:
            self._by_channel[channel_id] = alive
        else:
            self._by_channel.pop(channel_id, None)


def _filename_mentioned(text: str, filename: str) -> bool:
    if not text or not filename:
        return False
    bare = filename.rsplit("/", 1)[-1]
    stem, _ext = os.path.splitext(bare)
    lowered = text.lower()
    if bare.lower() in lowered:
        return True
    if stem and len(stem) >= 3:
        # Word-ish boundary: avoid matching tiny stems inside unrelated words.
        pattern = re.compile(
            rf"(?<![A-Za-z0-9_]){re.escape(stem)}(?![A-Za-z0-9_])",
            re.IGNORECASE,
        )
        return pattern.search(text) is not None
    return False


def _document_mentioned(text: str, doc: ExtractedDocument) -> bool:
    if _filename_mentioned(text, doc.filename):
        return True
    url = (doc.source_url or "").strip()
    if not url or not text:
        return False
    lowered = text.lower()
    if url.lower() in lowered:
        return True
    try:
        from urllib.parse import urlparse

        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    if host and len(host) >= 3 and host in lowered:
        return True
    return False


def format_recent_documents_block(
    selected: Sequence[SelectedDocument],
    *,
    skipped: Sequence[ExtractedDocument] = (),
) -> str:
    """XML block for the generation prompt. Empty string when nothing to inject."""
    if not selected and not skipped:
        return ""
    lines = [
        '<recent_documents note="Only files selected for this turn. Not ambient chat.">'
    ]
    for item in selected:
        doc = item.document
        truncated_attr = ' truncated="true"' if doc.truncated else ""
        url_attr = (
            f' url="{_xml_attr(doc.source_url)}"' if doc.source_url else ""
        )
        method_attr = (
            f' method="{_xml_attr(doc.unfurl_method)}"' if doc.unfurl_method else ""
        )
        lines.append(
            f'  <document filename="{_xml_attr(doc.filename)}" '
            f'author="{_xml_attr(doc.author_name)}" '
            f'reason="{_xml_attr(item.reason)}"{truncated_attr}{url_attr}{method_attr}>'
        )
        lines.append(doc.text)
        lines.append("  </document>")
    for doc in skipped:
        lines.append(f"  {format_skipped_label(doc)}")
    lines.append("</recent_documents>")
    return "\n".join(lines) + "\n\n"


def documents_prompt_debug(
    selected: Sequence[SelectedDocument],
    *,
    preview_chars: int = PREVIEW_CHARS,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in selected:
        doc = item.document
        row: dict[str, Any] = {
            "filename": doc.filename,
            "author": doc.author_name,
            "reason": item.reason,
            "chars": doc.char_count,
            "truncated": doc.truncated,
            "preview": (doc.text[:preview_chars] if doc.text else ""),
        }
        if doc.source_url:
            row["source_url"] = doc.source_url
        if doc.unfurl_method:
            row["unfurl_method"] = doc.unfurl_method
        rows.append(row)
    return rows


def _xml_attr(value: str) -> str:
    return (
        (value or "")
        .replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
