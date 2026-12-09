"""In-process fan-out event bus for the operator console."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from collections import deque
from pathlib import Path
from threading import Lock
from typing import Any, AsyncIterator, Iterable

logger = logging.getLogger(__name__)


ERROR_KINDS = frozenset(
    {"llm_error", "reply_error", "background_error", "evaluator_error", "provider_error", "error"}
)
_STOP = object()
# JSON numbers above this lose precision in the browser (Number.MAX_SAFE_INTEGER).
_JS_MAX_SAFE_INTEGER = (1 << 53) - 1


def jsonable_event(event: dict[str, Any]) -> dict[str, Any]:
    """Copy an event so Discord snowflakes survive JSON.parse in the console UI."""
    return _jsonable(event)


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int) and abs(value) > _JS_MAX_SAFE_INTEGER:
        return str(value)
    return value


class EventBus:
    def __init__(
        self,
        maxlen: int = 500,
        *,
        path: str | os.PathLike[str] | None = None,
        save_interval: float = 1.0,
    ) -> None:
        if maxlen < 1:
            raise ValueError("maxlen must be at least 1")
        self._buffer: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._subscribers: list[asyncio.Queue[Any]] = []
        self._lock = Lock()
        self._write_lock = Lock()
        self._closed = False
        self.path = Path(path) if path else None
        self._save_interval = max(0.0, float(save_interval))
        self._dirty = False
        self._save_in_flight = False
        self._last_save_mono = 0.0
        if self.path is not None:
            self.load()

    @property
    def closed(self) -> bool:
        return self._closed

    def emit(self, kind: str, **payload: Any) -> dict[str, Any]:
        event = {
            "id": uuid.uuid4().hex[:12],
            "ts": time.time(),
            "kind": kind,
            **payload,
        }
        with self._lock:
            if self._closed:
                return event
            self._buffer.append(event)
            self._dirty = True
            subscribers = list(self._subscribers)
        self._maybe_save()
        for queue in subscribers:
            self._push(queue, event)
        return event

    def recent(self, limit: int | None = None) -> list[dict[str, Any]]:
        with self._lock:
            events = list(self._buffer)
        if limit is not None:
            return events[-limit:]
        return events

    def traces_for(self, trace_id: str) -> list[dict[str, Any]]:
        return [event for event in self.recent() if event.get("trace_id") == trace_id]

    def error_count_since(self, seconds: float) -> int:
        cutoff = time.time() - seconds
        return sum(
            1
            for event in self.recent()
            if event["ts"] >= cutoff and event.get("kind") in ERROR_KINDS
        )

    def clear(self) -> None:
        with self._lock:
            self._buffer.clear()
            self._dirty = False

    def load(self) -> bool:
        if self.path is None or not self.path.exists():
            return False
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        events: list[Any]
        if isinstance(raw, dict):
            events = raw.get("events") if isinstance(raw.get("events"), list) else []
        elif isinstance(raw, list):
            events = raw
        else:
            return False
        restored: list[dict[str, Any]] = []
        for item in events:
            if isinstance(item, dict) and item.get("kind"):
                restored.append(item)
        with self._lock:
            self._buffer.clear()
            self._buffer.extend(restored[-self._buffer.maxlen :])
            self._dirty = False
        return bool(restored)

    def save(self, *, force: bool = True) -> bool:
        if self.path is None:
            return False
        with self._lock:
            if not force and not self._dirty:
                return False
            payload = {"events": list(self._buffer)}
            self._dirty = False
            self._last_save_mono = time.monotonic()
        self._write(payload)
        return True

    def close(self) -> None:
        """Unblock SSE subscribers so uvicorn can shut down."""
        try:
            self.save()
        except OSError:
            logger.exception("Failed to persist console events")
        with self._lock:
            if self._closed:
                subscribers: list[asyncio.Queue[Any]] = []
            else:
                self._closed = True
                subscribers = list(self._subscribers)
                self._subscribers.clear()
        for queue in subscribers:
            self._push(queue, _STOP)

    def _maybe_save(self) -> None:
        if self.path is None:
            return
        now = time.monotonic()
        with self._lock:
            if not self._dirty or self._save_in_flight:
                return
            if now - self._last_save_mono < self._save_interval:
                return
            payload = {"events": list(self._buffer)}
            self._dirty = False
            self._last_save_mono = now
            self._save_in_flight = True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is None:
            try:
                self._write(payload)
            except OSError:
                logger.exception("Failed to persist console events")
                with self._lock:
                    self._dirty = True
            finally:
                with self._lock:
                    self._save_in_flight = False
            return

        def _bg_write() -> None:
            try:
                self._write(payload)
            except OSError:
                logger.exception("Failed to persist console events")
                with self._lock:
                    self._dirty = True
            finally:
                with self._lock:
                    self._save_in_flight = False

        try:
            loop.run_in_executor(None, _bg_write)
        except Exception:
            with self._lock:
                self._dirty = True
                self._save_in_flight = False

    def _write(self, payload: dict[str, Any]) -> None:
        if self.path is None:
            return
        with self._write_lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp_path.write_text(
                json.dumps(payload, ensure_ascii=False, default=str),
                encoding="utf-8",
            )
            os.replace(tmp_path, self.path)

    def subscribe(self) -> asyncio.Queue[Any]:
        queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=200)
        with self._lock:
            if not self._closed:
                self._subscribers.append(queue)
            else:
                self._push(queue, _STOP)
                return queue
        return queue

    def unsubscribe(self, queue: asyncio.Queue[Any]) -> None:
        with self._lock:
            try:
                self._subscribers.remove(queue)
            except ValueError:
                pass

    async def stream(
        self, *, replay: Iterable[dict[str, Any]] | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        queue = self.subscribe()
        try:
            if self._closed:
                return
            if replay is not None:
                for event in replay:
                    yield event
            else:
                for event in self.recent():
                    yield event
            while not self._closed:
                event = await queue.get()
                if event is _STOP or self._closed:
                    return
                yield event
        finally:
            self.unsubscribe(queue)

    @staticmethod
    def _push(queue: asyncio.Queue[Any], item: Any) -> None:
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                queue.put_nowait(item)
            except asyncio.QueueFull:
                pass
