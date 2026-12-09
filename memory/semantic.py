"""Small-scale semantic retrieval with SQLite-cached embeddings."""

from __future__ import annotations

import asyncio
import json
import math
import sqlite3
from dataclasses import dataclass
from functools import partial
from collections.abc import Iterable, Sequence
from typing import Awaitable, Callable

from .store import MemoryStore, to_iso, utc_now
from .index_queue import embed_with_deadline
from memory.vectors import decode_vector, encode_vector_f32


EmbedCallback = Callable[[str], Awaitable[list[float]]]
EmbedBatchCallback = Callable[[Sequence[str]], Awaitable[list[list[float]]]]
_UNSET = object()


@dataclass(frozen=True)
class SemanticHit:
    memory_type: str
    memory_id: int
    text: str
    score: float


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    denominator = math.sqrt(sum(v * v for v in left)) * math.sqrt(
        sum(v * v for v in right)
    )
    if denominator == 0:
        return 0.0
    return sum(a * b for a, b in zip(left, right)) / denominator


class SemanticRetriever:
    def __init__(
        self,
        store: MemoryStore,
        embed: EmbedCallback,
        *,
        model_id: str,
        top_k: int = 5,
        minimum_score: float = 0.55,
        embed_batch: EmbedBatchCallback | None = None,
        timeout_seconds: float = 1.0,
    ) -> None:
        self.store = store
        self.embed = embed
        self.embed_batch = embed_batch
        self.model_id = model_id
        self.top_k = max(1, top_k)
        self.minimum_score = minimum_score
        self.timeout_seconds = max(0.1, float(timeout_seconds))
        self.index_queue = None

    async def retrieve(
        self, *, guild_id: int, query: str,
        model_id: str | None = None, embed: EmbedCallback | None = None,
        embed_batch: EmbedBatchCallback | None | object = _UNSET,
        stats: dict | None = None,
        exclude_keys: Iterable[tuple[str, int]] = (),
    ) -> tuple[SemanticHit, ...]:
        model_id = model_id or self.model_id
        embed = embed or self.embed
        batch_embed = self.embed_batch if embed_batch is _UNSET else embed_batch
        stats = stats if stats is not None else {}
        stats.update(candidates=0, cache_hits=0, requests=0)
        if not query.strip():
            return ()
        try:
            async with asyncio.timeout(self.timeout_seconds):
                candidates = await asyncio.to_thread(self._candidates, guild_id, model_id)
                cached = [(row, vector) for row, vector in candidates if vector is not None]
                stats.update(candidates=len(candidates), cache_hits=len(cached))
                if self.index_queue is not None:
                    use_batch = batch_embed is not None and hasattr(self.index_queue, "add_batch")
                    for row, vector in candidates:
                        if vector is None:
                            item_key = ("confirmed", guild_id, *row, model_id)
                            if use_batch:
                                self.index_queue.add_batch(
                                    ("confirmed_batch", guild_id, model_id),
                                    item_key,
                                    row,
                                    partial(self._index_batch, guild_id, model_id, batch_embed),
                                )
                            else:
                                self.index_queue.add(
                                    item_key,
                                    partial(self._index, guild_id, row, model_id, embed),
                                )
                if not cached:
                    if candidates:
                        stats["fallback"] = "cold_cache"
                    return ()
                stats["requests"] = 1
                query_vector = await embed_with_deadline(embed, query)
                return await asyncio.to_thread(self._rank_cached, query_vector, cached, frozenset(exclude_keys))
        except TimeoutError:
            stats["fallback"] = "timeout"
        except Exception as exc:
            stats["fallback"] = "unavailable"
            status = getattr(exc, "status_code", None)
            if status is not None:
                stats["http_status"] = status
        return ()

    def _rank_cached(self, query_vector, cached, exclude_keys=frozenset()):
        hits = []
        for row, vector in cached:
            if (row[0], row[1]) in exclude_keys:
                continue
            score = cosine_similarity(query_vector, vector)
            if score >= self.minimum_score:
                hits.append(SemanticHit(*row, score))
        hits.sort(key=lambda hit: (-hit.score, hit.memory_type, hit.memory_id))
        return tuple(hits[: self.top_k])

    _SOURCE_TABLES = {
        "profile": ("member_profiles", "display_name", "content"),
        "meme": ("memes", "term", "meaning"),
        "event": ("events", "title", "content"),
    }

    def _candidates(self, guild_id, model_id):
        candidates = " UNION ALL ".join(
            f"""SELECT '{kind}' AS kind, id, {label} || ': ' || {content} AS text
                FROM {table} WHERE guild_id=? AND status='confirmed'"""
            for kind, (table, label, content) in self._SOURCE_TABLES.items()
        )
        with self.store.connect() as connection:
            rows = connection.execute(
                f"""WITH candidates AS ({candidates})
                    SELECT c.*, e.vector_json FROM candidates c
                    LEFT JOIN memory_embeddings e ON e.memory_type=c.kind
                        AND e.memory_id=c.id AND e.model_id=?""",
                (guild_id, guild_id, guild_id, model_id),
            )
            return [
                ((row["kind"], row["id"], row["text"]),
                 decode_vector(row["vector_json"]) if row["vector_json"] else None)
                for row in rows
            ]

    async def current_hits(self, guild_id, hits):
        if not hits:
            return ()
        try:
            async with asyncio.timeout(self.timeout_seconds):
                return await asyncio.to_thread(self._current_hits, guild_id, hits)
        except (TimeoutError, sqlite3.Error):
            return ()

    def _current_hits(self, guild_id, hits):
        with self.store.connect() as connection:
            return tuple(
                hit for hit in hits if self._eligible(
                    connection, guild_id, (hit.memory_type, hit.memory_id, hit.text)
                )
            )

    def _eligible(self, connection, guild_id, row):
        kind, memory_id, text = row
        table, label, content = self._SOURCE_TABLES[kind]
        current = connection.execute(
            f"""SELECT 1 FROM {table} WHERE guild_id=? AND id=?
                AND status='confirmed'
                AND {label} || ': ' || {content}=?""",
            (guild_id, memory_id, text),
        ).fetchone()
        return current is not None

    async def _index(self, guild_id, row, model_id, embed):
        if not await asyncio.to_thread(self._check, guild_id, row):
            return
        await self.index_queue.wait_idle()
        vector = await embed(row[2])
        await asyncio.to_thread(self._write, guild_id, row, model_id, vector)

    async def _index_batch(self, guild_id, model_id, embed_batch, rows):
        eligible = await asyncio.to_thread(self._check_many, guild_id, rows)
        if not eligible:
            return
        await self.index_queue.wait_idle()
        vectors = await embed_batch([row[2] for row in eligible])
        if len(vectors) != len(eligible):
            raise ValueError("Embedding batch size mismatch")
        await asyncio.to_thread(self._write_many, guild_id, eligible, model_id, vectors)

    def _check(self, guild_id, row):
        with self.store.connect() as connection:
            return self._eligible(connection, guild_id, row)

    def _check_many(self, guild_id, rows):
        with self.store.connect() as connection:
            return [row for row in rows if self._eligible(connection, guild_id, row)]

    def _write(self, guild_id, row, model_id, vector):
        with self.store.transaction() as connection:
            if self._eligible(connection, guild_id, row):
                connection.execute(
                    """INSERT OR REPLACE INTO memory_embeddings
                       (memory_type, memory_id, model_id, vector_json, updated_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (*row[:2], model_id, encode_vector_f32(vector), to_iso(utc_now())),
                )

    def _write_many(self, guild_id, rows, model_id, vectors):
        now_iso = to_iso(utc_now())
        with self.store.transaction() as connection:
            for row, vector in zip(rows, vectors):
                if self._eligible(connection, guild_id, row):
                    connection.execute(
                        """INSERT OR REPLACE INTO memory_embeddings
                           (memory_type, memory_id, model_id, vector_json, updated_at)
                           VALUES (?, ?, ?, ?, ?)""",
                        (*row[:2], model_id, encode_vector_f32(vector), now_iso),
                    )
