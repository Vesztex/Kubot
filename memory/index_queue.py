"""Bounded, single-worker queue for lazy memory index updates."""

import asyncio
import logging
from collections.abc import Callable, Sequence
from contextvars import Context
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class _BatchEntry:
    group_key: Any
    item: Any
    handler: Callable[[Sequence[Any]], Any]
    max_batch: int = 32


async def embed_with_deadline(embed, text):
    """Let the caller's deadline win while gateway cancellation settles."""
    task = asyncio.create_task(embed(text))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        task.cancel()
        task.add_done_callback(_consume_result)
        raise


def _consume_result(task):
    if not task.cancelled():
        task.exception()


class IndexQueue:
    def __init__(self, busy, limit=256):
        self.busy = busy
        self.limit = limit
        self.pending = {}
        self.task = None

    def add(self, key, work):
        if key in self.pending or len(self.pending) >= self.limit:
            return
        self.pending[key] = work
        if self.task is None:
            self.task = asyncio.create_task(self._run(), context=Context())

    def add_batch(self, group_key, item_key, item, handler, *, max_batch=32):
        if item_key in self.pending or len(self.pending) >= self.limit:
            return
        self.pending[item_key] = _BatchEntry(
            group_key=group_key,
            item=item,
            handler=handler,
            max_batch=max(1, int(max_batch)),
        )
        if self.task is None:
            self.task = asyncio.create_task(self._run(), context=Context())

    async def _run(self):

        try:
            while self.pending:
                await self.wait_idle()
                key = next(iter(self.pending))
                work = self.pending[key]
                if isinstance(work, _BatchEntry):
                    batch_keys = [key]
                    batch_items = [work.item]
                    if work.max_batch > 1:
                        for candidate_key, entry in list(self.pending.items()):
                            if candidate_key == key:
                                continue
                            if isinstance(entry, _BatchEntry) and entry.group_key == work.group_key:
                                batch_keys.append(candidate_key)
                                batch_items.append(entry.item)
                                if len(batch_keys) >= work.max_batch:
                                    break
                    try:
                        await work.handler(batch_items)
                    except Exception:
                        logging.getLogger(__name__).warning("Memory index batch update failed")
                    finally:
                        for done_key in batch_keys:
                            self.pending.pop(done_key, None)
                    continue
                try:
                    await work()
                except Exception:
                    logging.getLogger(__name__).warning("Memory index update failed")
                finally:
                    self.pending.pop(key, None)
        finally:
            self.task = None

    async def wait_idle(self):
        while self.busy():
            await asyncio.sleep(0.25)

    async def close(self):
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self.pending.clear()
