"""One in-flight reply per person: typing, optional reaction, nudge or supersede.

A second person in the same channel gets their own job. That reply is marked
to use Discord's reply so it stays attached to their message.
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Hashable, Literal


ReplyOutcome = Literal["started", "nudge", "superseded"]
Run = Callable[[], Awaitable[None]]

_MENTION_TOKEN = re.compile(r"<@!?\d+>|<@&\d+>|<#\d+>")
_logger = logging.getLogger(__name__)


def looks_like_nudge(
    text: str,
    *,
    attachments: Any = (),
    stickers: Any = (),
    aliases: tuple[str, ...] | list[str] = (),
) -> bool:
    """True when a ping adds no new words and no new media.

    Mention tokens, bot aliases, and leftover punctuation do not count.
    """
    if attachments or stickers:
        return False
    cleaned = _MENTION_TOKEN.sub(" ", text or "")
    names = sorted(
        {str(item).strip() for item in aliases if str(item).strip()},
        key=len,
        reverse=True,
    )
    for alias in names:
        cleaned = re.sub(re.escape(alias), " ", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.replace("@", " ")
    return not any(ch.isalnum() for ch in cleaned)


def _message_id(message: Any) -> int | None:
    raw = getattr(message, "id", None)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _message_is_newer(incoming: Any, current: Any) -> bool:
    new_id = _message_id(incoming)
    old_id = _message_id(current)
    if new_id is None or old_id is None:
        return False
    return new_id > old_id


@asynccontextmanager
async def _maybe_typing(message: Any):
    channel = getattr(message, "channel", None)
    typing = getattr(channel, "typing", None)
    if not callable(typing):
        yield
        return
    async with typing():
        yield


@dataclass
class _ReplyJob:
    message: Any
    task: asyncio.Task[None]
    delivered: bool = False
    thread_reply: bool = False


def _author_id(message: Any) -> Hashable:
    """People we cannot tell apart share one slot, so a bare ping still coalesces."""
    author = getattr(getattr(message, "author", None), "id", None)
    if author is None:
        return 0
    return author


class ChannelReplyCoordinator:
    """At most one generating reply per person in a channel.

    The same person's empty ping while their job is still generating is a
    nudge and is swallowed. New text or media from that person cancels only
    their job. Someone else starts a parallel job and is marked for a Discord
    reply. A job that has already started sending is left alone.
    """

    def __init__(
        self,
        *,
        is_nudge: Callable[[Any], bool] | None = None,
        working_emoji: Callable[[], str] | None = None,
        bot_user: Callable[[], Any] | None = None,
    ) -> None:
        self._is_nudge = is_nudge or (lambda message: looks_like_nudge(
            getattr(message, "content", "") or "",
            attachments=getattr(message, "attachments", ()) or (),
            stickers=getattr(message, "stickers", ()) or (),
        ))
        self._working_emoji = working_emoji or (lambda: "⏳")
        self._bot_user = bot_user or (lambda: None)
        self._jobs: dict[tuple[Hashable, Hashable], _ReplyJob] = {}
        self._submit_locks: dict[tuple[Hashable, Hashable], asyncio.Lock] = {}
        self._submit_lock_refs: dict[tuple[Hashable, Hashable], int] = {}

    @asynccontextmanager
    async def _key_lock(self, key: tuple[Hashable, Hashable]):
        lock = self._submit_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._submit_locks[key] = lock
        self._submit_lock_refs[key] = self._submit_lock_refs.get(key, 0) + 1
        try:
            async with lock:
                yield
        finally:
            remaining = self._submit_lock_refs.get(key, 1) - 1
            if remaining <= 0:
                self._submit_lock_refs.pop(key, None)
                self._submit_locks.pop(key, None)
            else:
                self._submit_lock_refs[key] = remaining

    def has_pending(self, channel_id):
        return any(key[0] == channel_id and not job.task.done() for key,job in list(self._jobs.items()))

    def is_nudge(self, message: Any) -> bool:
        try:
            return bool(self._is_nudge(message))
        except Exception:
            _logger.debug("Nudge check failed", exc_info=True)
            return False

    def _key(self, channel_id: Hashable, message: Any) -> tuple[Hashable, Hashable]:
        return (channel_id, _author_id(message))

    def wants_discord_reply(self, channel_id: Hashable, message: Any) -> bool:
        """True when this person asked while someone else's reply was still generating."""
        job = self._jobs.get(self._key(channel_id, message))
        return bool(job and job.thread_reply)

    def has_inflight(self, channel_id: Hashable) -> bool:
        """True when any reply job for this channel is still generating before delivery."""
        return any(
            channel == channel_id and not job.task.done() and not job.delivered
            for (channel, _author), job in self._jobs.items()
        )

    def has_author_inflight(self, channel_id: Hashable, message: Any) -> bool:
        """True when this author already has an undelivered reply generating in the channel."""
        job = self._jobs.get(self._key(channel_id, message))
        return bool(job is not None and not job.task.done() and not job.delivered)

    async def wait_inflight(self, channel_id: Hashable, *, timeout: float = 20.0) -> bool:
        """Wait for currently generating replies in this channel to finish."""
        tasks = [
            job.task
            for (channel, _author), job in list(self._jobs.items())
            if channel == channel_id and not job.task.done() and not job.delivered
        ]
        if not tasks:
            return False
        try:
            await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True),
                timeout=timeout,
            )
        except TimeoutError:
            pass
        return True

    def _others_inflight(self, channel_id: Hashable, author_id: Hashable) -> bool:
        for (channel, author), job in self._jobs.items():
            if channel != channel_id or author == author_id:
                continue
            if job.task.done() or job.delivered:
                continue
            return True
        return False

    def mark_delivered(self, channel_id: Hashable, message: Any = None) -> None:
        """The job has started sending; do not cancel it for a later ping."""
        incoming = _message_id(message) if message is not None else None
        matches = [job for (channel, _author), job in self._jobs.items() if channel == channel_id]
        if not matches:
            return
        if incoming is not None:
            for job in matches:
                if _message_id(job.message) == incoming:
                    job.delivered = True
                    return
            return
        if len(matches) == 1:
            matches[0].delivered = True

    async def submit(
        self,
        channel_id: Hashable,
        message: Any,
        run: Run,
        *,
        force: bool,
    ) -> tuple[ReplyOutcome, asyncio.Task[None] | None]:
        """Start, swallow, or replace this person's job.

        ``force`` is the directed mention/DM path. Autonomous callers pass
        False so they do not restart a reply that is already answering the
        same or an older message. Another person's question is left running.
        """
        key = self._key(channel_id, message)
        async with self._key_lock(key):
            existing = self._jobs.get(key)
            inflight = (
                existing is not None
                and not existing.task.done()
                and not existing.delivered
            )
            outcome: ReplyOutcome = "started"
            if inflight and existing is not None:
                if self.is_nudge(message) or (
                    not force and not _message_is_newer(message, existing.message)
                ):
                    _logger.info(
                        "Reply nudge swallowed channel_id=%s author_id=%s force=%s",
                        channel_id,
                        key[1],
                        force,
                    )
                    return "nudge", None
                await self._cancel_job(key, existing)
                outcome = "superseded"
                _logger.info(
                    "Reply superseded channel_id=%s author_id=%s force=%s",
                    channel_id,
                    key[1],
                    force,
                )

            thread_reply = self._others_inflight(channel_id, key[1])
            task = asyncio.create_task(
                self._guard(channel_id, message, run),
                name=f"reply-job-{channel_id}-{key[1]}",
            )
            self._jobs[key] = _ReplyJob(
                message=message, task=task, thread_reply=thread_reply
            )
            task.add_done_callback(lambda completed, job_key=key: self._discard(job_key, completed))
            return outcome, task

    async def cancel(self, channel_id: Hashable) -> None:
        keys = [key for key in list(self._jobs) if key[0] == channel_id]
        for key in keys:
            job = self._jobs.get(key)
            if job is None or job.delivered or job.task.done():
                continue
            await self._cancel_job(key, job)

    async def wait(self, channel_id: Hashable) -> None:
        tasks = [
            job.task
            for (channel, _author), job in list(self._jobs.items())
            if channel == channel_id
        ]
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                current = asyncio.current_task()
                cancelling = getattr(current, "cancelling", None)
                if callable(cancelling) and cancelling():
                    raise
            except Exception:
                _logger.debug("Reply job finished with an error", exc_info=True)

    async def close(self) -> None:
        jobs = tuple(self._jobs.values())
        self._jobs.clear()
        pending: list[asyncio.Task[None]] = []
        for job in jobs:
            if job.delivered or job.task.done():
                continue
            job.task.cancel()
            pending.append(job.task)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def _cancel_job(self, key: tuple[Hashable, Hashable], job: _ReplyJob) -> None:
        current = self._jobs.get(key)
        if current is job:
            self._jobs.pop(key, None)
        if job.delivered or job.task.done():
            return
        job.task.cancel()
        try:
            await job.task
        except asyncio.CancelledError:
            pass
        except Exception:
            _logger.exception("Reply job failed while being superseded")

    def _discard(
        self, key: tuple[Hashable, Hashable], completed: asyncio.Task[None]
    ) -> None:
        current = self._jobs.get(key)
        if current is not None and current.task is completed:
            self._jobs.pop(key, None)

    async def _guard(self, channel_id: Hashable, message: Any, run: Run) -> None:
        emoji = await self._show_working(message)
        try:
            async with _maybe_typing(message):
                await run()
        except asyncio.CancelledError:
            raise
        except Exception:
            _logger.exception("Channel reply job failed channel_id=%s", channel_id)
        finally:
            await self._clear_working_reaction(message, emoji)

    async def _show_working(self, message: Any) -> str:
        emoji = ""
        try:
            emoji = (self._working_emoji() or "").strip()
        except Exception:
            _logger.debug("Working emoji lookup failed", exc_info=True)
            return ""
        if not emoji:
            return ""
        add = getattr(message, "add_reaction", None)
        if not callable(add):
            return ""
        try:
            await add(emoji)
        except asyncio.CancelledError:
            raise
        except Exception:
            _logger.debug("Failed to add working reaction", exc_info=True)
            return ""
        return emoji

    async def _clear_working_reaction(self, message: Any, emoji: str) -> None:
        if not emoji:
            return
        user = None
        try:
            user = self._bot_user()
        except Exception:
            _logger.debug("Bot user lookup failed", exc_info=True)
        remove = getattr(message, "remove_reaction", None)
        if user is None or not callable(remove):
            return
        try:
            await remove(emoji, user)
        except asyncio.CancelledError:
            raise
        except Exception:
            _logger.debug("Failed to clear working reaction", exc_info=True)
