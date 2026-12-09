from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Hashable


ChannelId = Hashable


@dataclass(frozen=True, slots=True)
class BufferedMessage:
    channel_id: ChannelId
    content: str
    author_id: Hashable | None = None
    message_id: Hashable | None = None
    timestamp: float = 0.0
    metadata: Any = None


class ChannelMessageBuffer:
    """A bounded rolling message buffer with independent channel windows."""

    def __init__(
        self,
        max_messages: int = 20,
        max_age_seconds: float | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_messages < 1:
            raise ValueError("max_messages must be at least 1")
        if max_age_seconds is not None and max_age_seconds <= 0:
            raise ValueError("max_age_seconds must be positive")
        self.max_messages = max_messages
        self.max_age_seconds = max_age_seconds
        self._clock = clock
        self._channels: dict[ChannelId, deque[BufferedMessage]] = {}

    def add(
        self,
        channel_id: ChannelId,
        content: str,
        *,
        author_id: Hashable | None = None,
        message_id: Hashable | None = None,
        timestamp: float | None = None,
        metadata: Any = None,
    ) -> BufferedMessage:
        if not isinstance(content, str):
            raise TypeError("content must be a string")
        message = BufferedMessage(
            channel_id=channel_id,
            content=content,
            author_id=author_id,
            message_id=message_id,
            timestamp=self._clock() if timestamp is None else timestamp,
            metadata=metadata,
        )
        queue = self._channels.setdefault(
            channel_id, deque(maxlen=self.max_messages)
        )
        queue.append(message)
        self._prune(channel_id, message.timestamp)
        return message

    def snapshot(
        self, channel_id: ChannelId, *, now: float | None = None
    ) -> tuple[BufferedMessage, ...]:
        self._prune(channel_id, self._clock() if now is None else now)
        return tuple(self._channels.get(channel_id, ()))

    def prune_expired(self, *, now: float | None = None) -> int:
        current = self._clock() if now is None else now
        before = sum(len(queue) for queue in self._channels.values())
        for channel_id in list(self._channels):
            self._prune(channel_id, current)
        return before - sum(len(queue) for queue in self._channels.values())

    def clear(self, channel_id: ChannelId | None = None) -> None:
        if channel_id is None:
            self._channels.clear()
        else:
            self._channels.pop(channel_id, None)

    def discard_messages(self, channel_id: ChannelId, message_ids: set[Hashable]) -> None:
        queue = self._channels.get(channel_id)
        if queue:
            self._channels[channel_id] = deque(
                (item for item in queue if item.message_id not in message_ids),
                maxlen=queue.maxlen,
            )

    def reconfigure(
        self,
        *,
        max_messages: int | None = None,
        max_age_seconds: float | None = None,
    ) -> None:
        if max_messages is not None:
            if max_messages < 1:
                raise ValueError("max_messages must be at least 1")
            self.max_messages = int(max_messages)
        if max_age_seconds is not None:
            if max_age_seconds <= 0:
                raise ValueError("max_age_seconds must be positive")
            self.max_age_seconds = float(max_age_seconds)
        now = self._clock()
        for channel_id in list(self._channels):
            queue = self._channels[channel_id]
            if max_messages is not None and queue.maxlen != self.max_messages:
                self._channels[channel_id] = deque(queue, maxlen=self.max_messages)
            self._prune(channel_id, now)

    def _prune(self, channel_id: ChannelId, now: float) -> None:
        queue = self._channels.get(channel_id)
        if not queue:
            return
        if self.max_age_seconds is not None:
            cutoff = now - self.max_age_seconds
            while queue and queue[0].timestamp < cutoff:
                queue.popleft()
        if not queue:
            self._channels.pop(channel_id, None)


DebounceCallback = Callable[
    [ChannelId, tuple[BufferedMessage, ...]], Awaitable[None] | None
]
HoldWhile = Callable[[ChannelId], bool]
DelayFor = Callable[[ChannelId], float]


class DebounceScheduler:
    """One debounce timer per channel.

    Waiting timers are replaced when a new event arrives (trailing quiet
    period). The first event in a burst also opens a max-wait window so a
    busy channel still evaluates. Once the callback has started it is not
    cancelled; a follow-up debounce is queued instead so a reply already in
    flight can finish.

    ``hold_while`` may stretch the quiet period (for example while a burst
    speaker is still typing) but never past ``max_wait_seconds``. A zero
    max-wait means no cap, and typing hold is skipped so a channel cannot
    stall forever.

    ``delay_for`` may return a per-channel trailing delay. Failures and
    missing callbacks fall back to ``delay_seconds``.
    """

    def __init__(
        self,
        buffer: ChannelMessageBuffer,
        callback: DebounceCallback,
        *,
        delay_seconds: float = 5.0,
        max_wait_seconds: float = 15.0,
        hold_while: HoldWhile | None = None,
        delay_for: DelayFor | None = None,
        logger: logging.Logger | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if delay_seconds < 0:
            raise ValueError("delay_seconds cannot be negative")
        if max_wait_seconds < 0:
            raise ValueError("max_wait_seconds cannot be negative")
        self.buffer = buffer
        self.callback = callback
        self.delay_seconds = delay_seconds
        self.max_wait_seconds = max_wait_seconds
        self.hold_while = hold_while
        self.delay_for = delay_for
        self.logger = logger or logging.getLogger(__name__)
        self._clock = clock
        self._tasks: dict[ChannelId, asyncio.Task[None]] = {}
        self._inflight: set[ChannelId] = set()
        self._reschedule: set[ChannelId] = set()
        self._window_started: dict[ChannelId, float] = {}
        self._closed = False

    @property
    def pending_count(self) -> int:
        return sum(not task.done() for task in self._tasks.values())

    def schedule(self, channel_id: ChannelId) -> asyncio.Task[None]:
        if self._closed:
            raise RuntimeError("scheduler is closed")
        running = self._tasks.get(channel_id)
        if (
            channel_id in self._inflight
            and running is not None
            and not running.done()
        ):
            self._reschedule.add(channel_id)
            return running
        if channel_id not in self._window_started:
            self._window_started[channel_id] = self._clock()
        self._replace_timer(channel_id)
        return self._tasks[channel_id]

    def extend_if_pending(self, channel_id: ChannelId) -> bool:
        """Reset the trailing delay without opening or stretching max-wait.

        No-op when nothing is waiting or the callback is already running, so
        typing cannot start an evaluator round by itself.
        """
        if self._closed:
            return False
        if channel_id in self._inflight:
            return False
        running = self._tasks.get(channel_id)
        if running is None or running.done():
            return False
        self._replace_timer(channel_id)
        return True

    def cancel(self, channel_id: ChannelId) -> bool:
        if channel_id in self._inflight:
            return False
        self._window_started.pop(channel_id, None)
        return self._cancel_task(channel_id)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._reschedule.clear()
        self._window_started.clear()
        tasks = tuple(self._tasks.values())
        self._tasks.clear()
        self._inflight.clear()
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def __aenter__(self) -> DebounceScheduler:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    def _channel_delay(self, channel_id: ChannelId) -> float:
        delay = self.delay_seconds
        if self.delay_for is not None:
            try:
                delay = float(self.delay_for(channel_id))
            except Exception:
                self.logger.exception("Debounce delay_for callback failed")
                delay = self.delay_seconds
        return max(0.0, delay)

    def _wait_seconds(self, channel_id: ChannelId) -> float:
        delay = self._channel_delay(channel_id)
        started = self._window_started.get(channel_id)
        cap = self.max_wait_seconds
        if started is None or cap <= 0:
            return delay
        remaining = cap - (self._clock() - started)
        return max(0.0, min(delay, remaining))

    def _hold_budget(self, channel_id: ChannelId) -> float:
        started = self._window_started.get(channel_id)
        cap = self.max_wait_seconds
        if started is None or cap <= 0:
            return 0.0
        return max(0.0, cap - (self._clock() - started))

    def _should_hold(self, channel_id: ChannelId) -> bool:
        if self.hold_while is None:
            return False
        try:
            return bool(self.hold_while(channel_id))
        except Exception:
            self.logger.exception("Debounce hold_while callback failed")
            return False

    def _cancel_task(self, channel_id: ChannelId) -> bool:
        task = self._tasks.pop(channel_id, None)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    def _replace_timer(self, channel_id: ChannelId) -> None:
        self._cancel_task(channel_id)
        task = asyncio.create_task(
            self._run(channel_id), name=f"evaluator-debounce-{channel_id}"
        )
        self._tasks[channel_id] = task
        task.add_done_callback(
            lambda completed, key=channel_id: self._discard(key, completed)
        )

    async def _run(self, channel_id: ChannelId) -> None:
        await asyncio.sleep(self._wait_seconds(channel_id))
        while self._hold_budget(channel_id) > 0 and self._should_hold(channel_id):
            wait = self._wait_seconds(channel_id)
            if wait <= 0:
                break
            await asyncio.sleep(wait)
        self._window_started.pop(channel_id, None)
        self._inflight.add(channel_id)
        try:
            result = self.callback(channel_id, self.buffer.snapshot(channel_id))
            if inspect.isawaitable(result):
                await result
        finally:
            self._inflight.discard(channel_id)

    def _discard(
        self, channel_id: ChannelId, completed: asyncio.Task[None]
    ) -> None:
        if self._tasks.get(channel_id) is completed:
            self._tasks.pop(channel_id, None)
        if completed.cancelled():
            self._reschedule.discard(channel_id)
            return
        error = completed.exception()
        if error is not None:
            self.logger.error(
                "Debounced evaluator callback failed",
                exc_info=(type(error), error, error.__traceback__),
            )
        if not self._closed and channel_id in self._reschedule:
            self._reschedule.discard(channel_id)
            self.schedule(channel_id)
