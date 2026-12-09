"""Markdown-safe Discord message splitting."""

from __future__ import annotations

from collections.abc import Iterator


def split_markdown_message(text: str, max_length: int = 2000) -> Iterator[str]:
    """
    Split text into Discord-safe chunks (<= max_length).

    Prefers paragraph / line / space boundaries so Markdown fences and lists
    are less likely to break mid-token. Falls back to hard cuts when needed.
    """
    if text is None:
        return

    content = str(text)
    if not content:
        return

    if len(content) <= max_length:
        yield content
        return

    start = 0
    length = len(content)
    while start < length:
        end = min(start + max_length, length)
        if end >= length:
            chunk = content[start:].strip("\n")
            if chunk:
                yield chunk
            break

        window = content[start:end]
        # Prefer split points in priority order
        split_at = max(
            window.rfind("\n\n"),
            window.rfind("\n"),
            window.rfind(" "),
        )
        if split_at <= 0:
            split_at = max_length

        chunk = content[start : start + split_at].strip("\n")
        if chunk:
            yield chunk
        start = start + split_at
        # Skip a single leading newline after a boundary
        while start < length and content[start] == "\n":
            start += 1
