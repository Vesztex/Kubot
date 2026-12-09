"""Discord message normalization and bounded multimodal assembly helpers."""

from __future__ import annotations

import asyncio
import html
import logging
import os
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterable, Mapping, Sequence


CUSTOM_EMOJI_RE = re.compile(r"<(a?):([A-Za-z0-9_~\-]+):(\d+)>")
# Models often emit <name:id> and drop the extra colon Discord needs.
MALFORMED_CUSTOM_EMOJI_RE = re.compile(r"<(?!a?:)([A-Za-z0-9_]+):(\d+)>")
# Prompt XML escapes <:name:id> to &lt;:name:id&gt;; models copy that into replies.
HTML_ESCAPED_CUSTOM_EMOJI_RE = re.compile(
    r"&lt;(a?):([A-Za-z0-9_]+):(\d+)&gt;", re.IGNORECASE
)
HTML_ESCAPED_MALFORMED_EMOJI_RE = re.compile(
    r"&lt;(?!a?:)([A-Za-z0-9_]+):(\d+)&gt;", re.IGNORECASE
)
# Shortcode expand on &lt;:name:id&gt; yields &lt;<:name:id>id&gt;.
HTML_WRAPPED_CUSTOM_EMOJI_RE = re.compile(
    r"&lt;(<(a?):([A-Za-z0-9_]+):(\d+)>)(?:\4)?&gt;", re.IGNORECASE
)
# Same mangling with raw angle brackets: <<:name:id>id>
ANGLE_WRAPPED_CUSTOM_EMOJI_RE = re.compile(
    r"<(<(a?):([A-Za-z0-9_]+):(\d+)>)(?:\4)?>"
)
# Leftover snowflake immediately after a valid token.
TRAILING_EMOJI_SNOWFLAKE_RE = re.compile(
    r"(<(a?):([A-Za-z0-9_]+):(\d+)>)(\4)(?!\d)"
)
EMOJI_SHORTCODE_RE = re.compile(r":([A-Za-z0-9_]+):")
STICKER_DIRECTIVE_RE = re.compile(r"\[\[sticker:(\d+)\]\]", re.IGNORECASE)
MAX_MEDIA_BYTES = 10 * 1024 * 1024
DEFAULT_DOWNLOAD_TIMEOUT = 12.0


def image_debug_enabled() -> bool:
    return os.getenv("IMAGE_DEBUG", "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class CustomEmoji:
    animated: bool
    name: str
    emoji_id: str

    @property
    def token(self) -> str:
        prefix = "a" if self.animated else ""
        return f"<{prefix}:{self.name}:{self.emoji_id}>"

    @property
    def cdn_url(self) -> str:
        extension = "gif" if self.animated else "png"
        return f"https://cdn.discordapp.com/emojis/{self.emoji_id}.{extension}"


@dataclass
class MessageParts:
    text: str = ""
    media: list[dict[str, Any]] = field(default_factory=list)
    sticker_ids: list[int] = field(default_factory=list)


class MediaBytesCache:
    """Bounded short-TTL byte cache so evaluator and reply skip duplicate downloads."""

    def __init__(
        self,
        *,
        max_entries: int = 24,
        ttl_seconds: float = 30.0,
        max_total_bytes: int = 8 * 1024 * 1024,
    ) -> None:
        self.max_entries = max(1, int(max_entries))
        self.ttl_seconds = max(0.1, float(ttl_seconds))
        self.max_total_bytes = max(1024, int(max_total_bytes))
        self._entries: OrderedDict[str, tuple[float, bytes, str]] = OrderedDict()
        self._total_bytes = 0

    def get(self, key: str) -> tuple[bytes, str] | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, data, mime = entry
        if time.monotonic() >= expires_at:
            self._entries.pop(key, None)
            self._total_bytes -= len(data)
            return None
        self._entries.move_to_end(key)
        return data, mime

    def set(self, key: str, data: bytes, mime: str) -> None:
        size = len(data)
        if size == 0 or size > self.max_total_bytes // 2:
            return
        self.prune_expired()
        old = self._entries.pop(key, None)
        if old is not None:
            self._total_bytes -= len(old[1])
        while self._entries and (
            len(self._entries) >= self.max_entries
            or self._total_bytes + size > self.max_total_bytes
        ):
            _, (_, evicted, _) = self._entries.popitem(last=False)
            self._total_bytes -= len(evicted)
        self._entries[key] = (time.monotonic() + self.ttl_seconds, data, mime)
        self._total_bytes += size

    def prune_expired(self) -> int:
        now = time.monotonic()
        expired = [k for k, (expires_at, _, _) in self._entries.items() if now >= expires_at]
        for key in expired:
            _, data, _ = self._entries.pop(key)
            self._total_bytes -= len(data)
        return len(expired)

    def clear(self) -> None:
        self._entries.clear()
        self._total_bytes = 0


def extract_custom_emojis(content: str) -> list[CustomEmoji]:
    return [
        CustomEmoji(bool(match.group(1)), match.group(2), match.group(3))
        for match in CUSTOM_EMOJI_RE.finditer(content or "")
    ]


def is_emoji_only(content: str) -> bool:
    emojis = extract_custom_emojis(content)
    return bool(emojis) and not CUSTOM_EMOJI_RE.sub("", content or "").strip()


def normalize_custom_emojis_for_prompt(content: str) -> str:
    """Represent custom emoji as nonverbal cues in model-facing text."""
    return CUSTOM_EMOJI_RE.sub("[自訂表情]", content or "")


def _emoji_token(name: str, emoji_id: Any, *, animated: bool) -> str:
    prefix = "a" if animated else ""
    return f"<{prefix}:{name}:{emoji_id}>"


def _guild_emoji_token_lookup(emojis: Iterable[Any]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for emoji in emojis or []:
        name = str(getattr(emoji, "name", "")).strip()
        emoji_id = getattr(emoji, "id", None)
        if not name or emoji_id is None or name in lookup:
            continue
        lookup[name] = _emoji_token(name, emoji_id, animated=bool(getattr(emoji, "animated", False)))
    return lookup


def build_emoji_reference(emojis: Iterable[Any], *, limit: int = 100) -> str:
    lines: list[str] = []
    for emoji in list(emojis)[: max(0, limit)]:
        name = str(getattr(emoji, "name", "")).strip()
        emoji_id = getattr(emoji, "id", None)
        if not name or emoji_id is None:
            continue
        lines.append(
            f"{name} -> {_emoji_token(name, emoji_id, animated=bool(getattr(emoji, 'animated', False)))}"
        )
    return "\n".join(lines)


def expand_guild_emoji_shortcodes(text: str, emojis: Iterable[Any]) -> str:
    """Rewrite :name: to <:name:id> when that custom emoji exists on this guild.

    Already-valid Discord tokens are left untouched so a copied <:name:id>
    is not broken apart. Unknown shortcodes stay as :name:.
    """
    if not text:
        return ""
    lookup = _guild_emoji_token_lookup(emojis)
    if not lookup:
        return text

    def expand_span(span: str) -> str:
        return EMOJI_SHORTCODE_RE.sub(lambda match: lookup.get(match.group(1), match.group(0)), span)

    parts: list[str] = []
    last = 0
    for match in CUSTOM_EMOJI_RE.finditer(text):
        parts.append(expand_span(text[last:match.start()]))
        parts.append(match.group(0))
        last = match.end()
    parts.append(expand_span(text[last:]))
    return "".join(parts)


def _guild_sticker_name_lookup(stickers: Iterable[Any]) -> dict[str, int]:
    lookup: dict[str, int] = {}
    for sticker in stickers or []:
        name = str(getattr(sticker, "name", "")).strip()
        sticker_id = getattr(sticker, "id", None)
        if not name or sticker_id is None or name in lookup:
            continue
        lookup[name] = int(sticker_id)
    return lookup


def expand_exact_guild_emoji_name(text: str, emojis: Iterable[Any]) -> str:
    """If the whole message is a guild emoji name, emit the renderable token."""
    stripped = (text or "").strip()
    if not stripped:
        return text or ""
    token = _guild_emoji_token_lookup(emojis).get(stripped)
    return token if token else text


def expand_exact_guild_sticker_name(text: str, stickers: Iterable[Any]) -> str:
    """If the whole message is a guild sticker name, emit a sendable directive."""
    stripped = (text or "").strip()
    if not stripped:
        return text or ""
    sticker_id = _guild_sticker_name_lookup(stickers).get(stripped)
    if sticker_id is None:
        return text
    return f"[[sticker:{sticker_id}]]"


def repair_malformed_guild_emoji_tokens(text: str, emojis: Iterable[Any]) -> str:
    """Rewrite <name:id> into <:name:id> when that emoji exists on this guild."""
    if not text:
        return ""
    lookup = _guild_emoji_token_lookup(emojis)
    if not lookup:
        return text

    def repair(match: re.Match[str]) -> str:
        name = match.group(1)
        return lookup.get(name, match.group(0))

    return MALFORMED_CUSTOM_EMOJI_RE.sub(repair, text)


def sanitize_outgoing_emoji_markup(text: str) -> str:
    """Fix HTML-escaped / double-wrapped custom emoji copied from prompt XML.

    History context stores reactions as XML attributes, so <:name:id> becomes
    &lt;:name:id&gt;. Models occasionally paste that into the reply. Expanding
    :name: inside then yields &lt;<:name:id>id&gt; — Discord renders the emoji
    but also shows the leftover snowflake and entity junk.
    """
    if not text:
        return ""
    cleaned = HTML_ESCAPED_CUSTOM_EMOJI_RE.sub(
        lambda match: f"<{match.group(1)}:{match.group(2)}:{match.group(3)}>",
        text,
    )
    cleaned = HTML_ESCAPED_MALFORMED_EMOJI_RE.sub(
        lambda match: f"<{match.group(1)}:{match.group(2)}>",
        cleaned,
    )
    cleaned = HTML_WRAPPED_CUSTOM_EMOJI_RE.sub(r"\1", cleaned)
    cleaned = ANGLE_WRAPPED_CUSTOM_EMOJI_RE.sub(r"\1", cleaned)
    cleaned = TRAILING_EMOJI_SNOWFLAKE_RE.sub(r"\1", cleaned)
    return cleaned


def escape_xml_text(value: Any) -> str:
    return html.escape(str(value), quote=False)


def escape_xml_attribute(value: Any) -> str:
    return html.escape(str(value), quote=True)


REACTION_EXCERPT_LIMIT = 80


def resolve_outgoing_reaction(emoji: str, guild: Any | None) -> Any | None:
    """Accept one unicode emoji, or a custom token owned by this guild."""
    text = (emoji or "").strip()
    if not text or len(text) > 64 or any(char.isspace() for char in text):
        return None
    match = CUSTOM_EMOJI_RE.fullmatch(text)
    if match is not None:
        if guild is None:
            return None
        try:
            emoji_id = int(match.group(3))
        except (TypeError, ValueError):
            return None
        for item in getattr(guild, "emojis", ()) or ():
            try:
                item_id = int(getattr(item, "id", -1))
            except (TypeError, ValueError):
                continue
            if item_id == emoji_id:
                return item
        return None
    if "<" in text or ">" in text or text.startswith(":"):
        return None
    return text


def bot_already_used_reaction(message: Any, emoji: Any) -> bool:
    """True when this bot already applied the same emoji on the message."""
    expected = format_reaction_emoji(emoji)
    if not expected:
        return False
    for reaction in getattr(message, "reactions", None) or ():
        if not getattr(reaction, "me", False):
            continue
        if format_reaction_emoji(getattr(reaction, "emoji", reaction)) == expected:
            return True
    return False


def format_reaction_emoji(emoji: Any) -> str:
    """Render a Discord emoji as a prompt-stable token."""
    emoji_id = getattr(emoji, "id", None)
    name = str(getattr(emoji, "name", "") or "").strip()
    if emoji_id is not None:
        prefix = "a" if bool(getattr(emoji, "animated", False)) else ""
        label = name or "emoji"
        return f"<{prefix}:{label}:{emoji_id}>"
    if name:
        return name
    token = str(emoji or "").strip()
    return token


def format_message_reactions(message: Any, *, limit: int = 8) -> str:
    """Compact reaction summary, e.g. '💀×3 <:sadge:123>×1'."""
    reactions = getattr(message, "reactions", None) or ()
    parts: list[str] = []
    for reaction in list(reactions)[: max(0, limit)]:
        emoji = format_reaction_emoji(getattr(reaction, "emoji", reaction))
        if not emoji:
            continue
        try:
            count = int(getattr(reaction, "count", 1) or 1)
        except (TypeError, ValueError):
            count = 1
        parts.append(f"{emoji}×{max(1, count)}")
    return " ".join(parts)


def format_reaction_buffer_line(
    *,
    reactor_name: str,
    emoji: str,
    target_author: str,
    target_excerpt: str,
    limit: int = REACTION_EXCERPT_LIMIT,
) -> str:
    excerpt = " ".join((target_excerpt or "").split())
    if len(excerpt) > limit:
        excerpt = excerpt[: limit - 1] + "…"
    reactor = reactor_name.strip() or "member"
    author = target_author.strip() or "member"
    if excerpt:
        return f"[reaction] {reactor} {emoji} on {author}: {excerpt}"
    return f"[reaction] {reactor} {emoji} on {author}"


async def fetch_bytes(
    session: Any,
    url: str,
    *,
    timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
    max_bytes: int = MAX_MEDIA_BYTES,
) -> tuple[bytes, str]:
    """Download one bounded HTTP resource and return bytes plus Content-Type."""
    async def _download() -> tuple[bytes, str]:
        async with session.get(url) as response:
            if response.status != 200:
                raise ValueError(f"HTTP {response.status}")
            declared = int(response.headers.get("Content-Length", "0") or 0)
            if declared > max_bytes:
                raise ValueError("media exceeds configured size limit")
            content = getattr(response, "content", None)
            if content is not None and hasattr(content, "iter_chunked"):
                buf = bytearray()
                async for chunk in content.iter_chunked(65536):
                    buf.extend(chunk)
                    if len(buf) > max_bytes:
                        raise ValueError("media exceeds configured size limit")
                payload = bytes(buf)
            else:
                payload = await response.read()
                if len(payload) > max_bytes:
                    raise ValueError("media exceeds configured size limit")
            mime = (response.headers.get("Content-Type", "") or "").split(";", 1)[0].lower()
            return payload, mime

    return await asyncio.wait_for(_download(), timeout=timeout)


async def build_message_parts(
    message: Any,
    *,
    session: Any,
    normalize_text: Callable[[Any], str],
    attachment_reader: Callable[[Any], Awaitable[bytes]] | None = None,
    max_media: int = 5,
    max_bytes: int = MAX_MEDIA_BYTES,
    media_cache: MediaBytesCache | None = None,
) -> MessageParts:
    """Build canonical text/media parts for current, referenced, or history messages."""
    raw_text = normalize_text(message).strip()
    parts = MessageParts(text=normalize_custom_emojis_for_prompt(raw_text))

    if is_emoji_only(raw_text):
        for emoji in extract_custom_emojis(raw_text)[:max_media]:
            try:
                cache_key = f"emoji:{emoji.cdn_url}"
                cached = media_cache.get(cache_key) if media_cache is not None else None
                if cached is not None:
                    data, mime = cached
                else:
                    data, mime = await fetch_bytes(
                        session, emoji.cdn_url, max_bytes=max_bytes
                    )
                    if media_cache is not None:
                        media_cache.set(cache_key, data, mime)
                parts.media.append(
                    {"data": data, "mime_type": mime or ("image/gif" if emoji.animated else "image/png"),
                     "filename": "emoji.gif" if emoji.animated else "emoji.png"}
                )
            except Exception:
                # The neutral marker still indicates a nonverbal reaction.
                continue

    read_attachment = attachment_reader or (lambda attachment: attachment.read())
    if image_debug_enabled():
        logging.info("image_debug stage=collect attachments=%d max_media=%d", len(getattr(message, "attachments", []) or []), max_media)
    for attachment in list(getattr(message, "attachments", []) or []):
        if len(parts.media) >= max_media:
            if image_debug_enabled():
                logging.info("image_debug stage=attachment result=skipped reason=media_limit")
            break
        filename = str(getattr(attachment, "filename", "attachment"))
        content_type = (getattr(attachment, "content_type", "") or "").lower()
        extension = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        # PDFs / text files are extracted separately (document_extract) —
        # never send them as OpenRouter image_url parts.
        if not (
            content_type.startswith("image/")
            or extension in {".png", ".jpg", ".jpeg", ".webp", ".gif"}
        ):
            if image_debug_enabled():
                logging.info("image_debug stage=attachment result=skipped reason=unsupported_type content_type=%r extension=%r", content_type, extension)
            continue
        try:
            declared_size = int(getattr(attachment, "size", 0) or 0)
            if declared_size > max_bytes:
                if image_debug_enabled():
                    logging.info("image_debug stage=attachment result=skipped reason=too_large bytes=%d limit=%d", declared_size, max_bytes)
                continue
            ident = getattr(attachment, "id", None) or getattr(attachment, "url", None)
            cache_key = (
                f"att:{ident}:{declared_size}"
                if media_cache is not None and attachment_reader is None and ident
                else None
            )
            cached = media_cache.get(cache_key) if cache_key is not None and media_cache is not None else None
            if cached is not None:
                data, cached_mime = cached
                if not content_type and cached_mime:
                    content_type = cached_mime
            else:
                data = await asyncio.wait_for(read_attachment(attachment), timeout=DEFAULT_DOWNLOAD_TIMEOUT)
                if len(data) > max_bytes:
                    if image_debug_enabled():
                        logging.info("image_debug stage=attachment result=skipped reason=too_large bytes=%d limit=%d", len(data), max_bytes)
                    continue
                if not content_type:
                    content_type = {
                        ".png": "image/png",
                        ".jpg": "image/jpeg",
                        ".jpeg": "image/jpeg",
                        ".webp": "image/webp",
                        ".gif": "image/gif",
                    }.get(extension, "application/octet-stream")
                if cache_key is not None and media_cache is not None:
                    media_cache.set(cache_key, data, content_type)
            parts.media.append(
                {"data": data, "mime_type": content_type, "filename": filename}
            )
            if image_debug_enabled():
                logging.info("image_debug stage=attachment result=loaded bytes=%d content_type=%r", len(data), content_type)
        except Exception as exc:
            if image_debug_enabled():
                logging.info("image_debug stage=attachment result=failed error_type=%s", type(exc).__name__)
            continue

    for sticker_item in list(getattr(message, "stickers", []) or []):
        if len(parts.media) >= max_media:
            break
        try:
            sticker = await sticker_item.fetch() if hasattr(sticker_item, "fetch") else sticker_item
            sticker_format = str(getattr(sticker, "format", "")).lower()
            sticker_name = str(getattr(sticker, "name", "unknown"))
            description = str(getattr(sticker, "description", "") or "")
            if "lottie" in sticker_format:
                parts.text = f"{parts.text}\n[sticker: {sticker_name} — {description}]".strip()
                continue
            sticker_ident = getattr(sticker, "id", None) or getattr(sticker, "url", "")
            cache_key = f"sticker:{sticker_ident}" if media_cache is not None and sticker_ident else None
            cached = media_cache.get(cache_key) if cache_key is not None and media_cache is not None else None
            if cached is not None:
                data, mime = cached
            else:
                data, mime = await fetch_bytes(session, str(sticker.url), max_bytes=max_bytes)
                if cache_key is not None and media_cache is not None:
                    media_cache.set(cache_key, data, mime)
            parts.media.append(
                {"data": data, "mime_type": mime or "image/png", "filename": f"sticker_{sticker_name}.png"}
            )
            sticker_id = getattr(sticker, "id", None)
            if sticker_id is not None:
                parts.sticker_ids.append(int(sticker_id))
        except Exception:
            continue

    return parts


def validate_guild_sticker_ids(guild: Any, sticker_ids: Iterable[int], *, limit: int = 3) -> list[Any]:
    """Resolve only stickers owned by the current guild."""
    available = {int(sticker.id): sticker for sticker in (getattr(guild, "stickers", []) or [])}
    resolved: list[Any] = []
    for sticker_id in sticker_ids:
        sticker = available.get(int(sticker_id))
        if sticker is not None and sticker not in resolved:
            resolved.append(sticker)
        if len(resolved) >= min(3, max(0, limit)):
            break
    return resolved


def extract_sticker_directives(text: str) -> tuple[str, list[int]]:
    sticker_ids = [int(match.group(1)) for match in STICKER_DIRECTIVE_RE.finditer(text or "")]
    clean_text = STICKER_DIRECTIVE_RE.sub("", text or "").strip()
    return clean_text, sticker_ids[:3]


CHANNEL_AMBIENT_HISTORY_OPEN = (
    '<channel_ambient_history note="Recent channel context for attribution, '
    "not a separate prompt. Resolve who said what and who owns each image:N; "
    "do not treat another author's text or image as the current speaker's. "
    "Answer the current turn, not an older message. "
    'reply_to links interleaved conversations by local message id.">'
)
CHANNEL_AMBIENT_HISTORY_CLOSE = "</channel_ambient_history>"


def media_binding_caption(
    media: Mapping[str, Any],
    *,
    current_speaker: str | None = None,
    current_speaker_id: str | None = None,
) -> str:
    """Short label placed immediately before an image part so models can bind it."""
    ref = str(media.get("ref") or "").strip()
    author = str(media.get("author") or "member").strip() or "member"
    filename = str(media.get("filename") or "attachment").strip() or "attachment"
    mime = str(media.get("mime_type") or "").lower()
    kind = "file" if mime and not mime.startswith("image/") else "image"
    source = str(media.get("source") or "").strip()
    bits: list[str] = []
    if ref:
        bits.append(f"{kind}:{ref}")
    else:
        bits.append(kind)
    bits.append(f"author={author}")
    author_id = str(media.get("author_id") or "")
    if author_id:
        bits.append(f"author_id={author_id}")
    if source == "current":
        bits.append("current_user_turn=true")
    elif source == "reply":
        bits.append("replied_context=true")
    else:
        msg_id = media.get("msg_id")
        if msg_id is not None and str(msg_id) != "":
            bits.append(f"msg={msg_id}")
    speaker = str(current_speaker or "").strip()
    if author_id and current_speaker_id:
        different_speaker = author_id != str(current_speaker_id)
    else:
        different_speaker = source == "buffer" or (
            speaker and author.casefold() != speaker.casefold() and source != "current"
        )
    if source != "current" and different_speaker:
        bits.append("not_current_speaker=true")
    bits.append(f"filename={filename}")
    return "[" + " ".join(bits) + "]"


def iter_interleaved_user_chunks(
    *,
    history_items: Sequence[tuple[str, Sequence[Mapping[str, Any]]]] = (),
    documents_block: str = "",
    reply_block: str = "",
    reply_media: Sequence[Mapping[str, Any]] = (),
    user_turn_block: str = "",
    current_media: Sequence[Mapping[str, Any]] = (),
) -> Iterable[tuple[str, Any]]:
    """Yield ``(\"text\", str)`` / ``(\"media\", mapping)`` in attribution order."""
    items = list(history_items or ())
    if items:
        yield ("text", f"{CHANNEL_AMBIENT_HISTORY_OPEN}\n")
        for xml, media_list in items:
            body = str(xml or "").rstrip("\n")
            yield ("text", f"{body}\n")
            for media in media_list or ():
                yield ("media", media)
        yield ("text", f"{CHANNEL_AMBIENT_HISTORY_CLOSE}\n\n")
    docs = str(documents_block or "")
    if docs:
        yield ("text", docs)
    reply = str(reply_block or "")
    if reply:
        yield ("text", reply)
    for media in reply_media or ():
        yield ("media", media)
    turn = str(user_turn_block or "")
    if turn:
        yield ("text", turn)
    for media in current_media or ():
        yield ("media", media)


def build_interleaved_openai_user_parts(
    *,
    history_items: Sequence[tuple[str, Sequence[Mapping[str, Any]]]] = (),
    documents_block: str = "",
    reply_block: str = "",
    reply_media: Sequence[Mapping[str, Any]] = (),
    user_turn_block: str = "",
    current_media: Sequence[Mapping[str, Any]] = (),
    detail: str | None = "high",
    current_speaker: str | None = None,
    current_speaker_id: str | None = None,
) -> list[dict[str, Any]]:
    """OpenAI/OpenRouter multimodal user content with images beside owners."""
    parts: list[dict[str, Any]] = []
    text_buf: list[str] = []

    def flush_text() -> None:
        if not text_buf:
            return
        parts.append({"type": "text", "text": "".join(text_buf)})
        text_buf.clear()

    for kind, payload in iter_interleaved_user_chunks(
        history_items=history_items,
        documents_block=documents_block,
        reply_block=reply_block,
        reply_media=reply_media,
        user_turn_block=user_turn_block,
        current_media=current_media,
    ):
        if kind == "text":
            text_buf.append(str(payload))
            continue
        flush_text()
        media = payload
        append_openai_image_parts(
            parts, (media,), detail=detail, current_speaker=current_speaker,
            current_speaker_id=current_speaker_id,
        )
    flush_text()
    return parts




def attached_image_manifest(
    media_files: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """JSON-safe image bindings with no bytes."""
    items: list[dict[str, Any]] = []
    for media in media_files:
        items.append(
            {
                "ref": str(media.get("ref") or ""),
                "msg_id": media.get("msg_id"),
                "author": str(media.get("author") or "member"),
                "filename": str(media.get("filename") or "attachment"),
                "source": str(media.get("source") or "buffer"),
                **({"author_id": str(media["author_id"])} if media.get("author_id") is not None else {}),
                **({"message_id": str(media["discord_message_id"])} if media.get("discord_message_id") is not None else {}),
            }
        )
    return items


def append_openai_image_parts(
    parts: list[dict[str, Any]],
    media_files: Iterable[Mapping[str, Any]],
    *,
    detail: str | None = None,
    current_speaker: str | None = None,
    current_speaker_id: str | None = None,
) -> None:
    """Append caption + image_url parts. Mutates *parts*."""
    import base64

    for media in media_files:
        caption = media_binding_caption(media, current_speaker=current_speaker, current_speaker_id=current_speaker_id)
        if caption:
            parts.append({"type": "text", "text": caption})
        mime = str(media.get("mime_type") or "image/png")
        data = media["data"]
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            mime = "image/png"
        elif data.startswith(b"\xff\xd8\xff"):
            mime = "image/jpeg"
        elif data.startswith((b"GIF87a", b"GIF89a")):
            mime = "image/gif"
        elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            mime = "image/webp"
        encoded = base64.b64encode(data).decode("ascii")
        image_url: dict[str, Any] = {"url": f"data:{mime};base64,{encoded}"}
        if detail:
            image_url["detail"] = detail
        parts.append({"type": "image_url", "image_url": image_url})




def prepare_outgoing_guild_content(text: str, guild: Any | None) -> tuple[str, list[Any]]:
    """Strip sticker directives and expand guild emoji shortcodes before send."""
    cleaned = sanitize_outgoing_emoji_markup(text)
    if guild is None:
        cleaned, sticker_ids = extract_sticker_directives(cleaned)
        return cleaned, []
    emojis = getattr(guild, "emojis", ()) or ()
    stickers = getattr(guild, "stickers", ()) or ()
    rewritten = expand_exact_guild_sticker_name(cleaned, stickers)
    cleaned, sticker_ids = extract_sticker_directives(rewritten)
    cleaned = expand_guild_emoji_shortcodes(cleaned, emojis)
    cleaned = repair_malformed_guild_emoji_tokens(cleaned, emojis)
    cleaned = sanitize_outgoing_emoji_markup(cleaned)
    cleaned = expand_exact_guild_emoji_name(cleaned, emojis)
    return cleaned, validate_guild_sticker_ids(guild, sticker_ids)
