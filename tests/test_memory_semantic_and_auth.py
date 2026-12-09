from datetime import datetime, timezone
import asyncio
from types import SimpleNamespace

import pytest

from memory import MemoryStore, MemoryWriter, SemanticRetriever
from memory.index_queue import IndexQueue


@pytest.mark.asyncio
async def test_semantic_retrieval_caches_vectors_for_all_confirmed_memories(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    writer = MemoryWriter(store)
    green = writer.create_pending(
        guild_id=1,
        memory_type="meme",
        payload={"term": "p", "meaning": "約 PUBG"},
    )
    red = writer.create_pending(
        guild_id=1,
        memory_type="meme",
        payload={"term": "private", "meaning": "trauma"},
    )
    writer.promote(green.id)
    writer.promote(red.id)
    calls = 0

    async def embed(_text):
        nonlocal calls
        calls += 1
        return [1.0, 0.0]

    retriever = SemanticRetriever(
        store, embed, model_id="test", minimum_score=0.5
    )
    busy = True
    retriever.index_queue = IndexQueue(lambda: busy)
    stats = {}
    assert await retriever.retrieve(guild_id=1, query="p", stats=stats) == ()
    assert await retriever.retrieve(guild_id=1, query="p") == ()
    assert stats == dict(candidates=2, cache_hits=0, requests=0, fallback="cold_cache")
    assert len(retriever.index_queue.pending) == 2 and calls == 0
    busy = False
    await retriever.index_queue.task
    first = await retriever.retrieve(guild_id=1, query="p")
    first_calls = calls
    second = await retriever.retrieve(guild_id=1, query="p")
    assert [hit.text for hit in first] == ["p: 約 PUBG", "private: trauma"]
    assert second == first
    assert calls == first_calls + 1  # second query only; candidate vector is cached

    switch_calls = []

    async def switched_embedding(text):
        switch_calls.append(text)
        return [0.0, 1.0, 0.0]

    assert await retriever.retrieve(
        guild_id=1, query="p", model_id="test/new", embed=switched_embedding
    ) == ()
    await retriever.index_queue.task
    assert await retriever.retrieve(
        guild_id=1, query="p", model_id="test/new", embed=switched_embedding
    ) == first
    assert switch_calls == ["p: 約 PUBG", "private: trauma", "p"]

    async def slow_embedding(_text):
        await asyncio.sleep(10)

    async with asyncio.timeout(1.5):
        assert await retriever.retrieve(guild_id=1, query="p", embed=slow_embedding, stats=stats) == ()
    assert stats["fallback"] == "timeout" and stats["requests"] == 1

    with store.transaction() as connection:
        connection.execute("DELETE FROM memes WHERE term='p'")
    assert [hit.text for hit in await retriever.current_hits(1, first)] == ["private: trauma"]
    await retriever.index_queue.close()


def test_pending_memory_keeps_authorization_metadata(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    writer = MemoryWriter(store)
    pending = writer.create_pending(
        guild_id=1,
        memory_type="member_profile",
        payload={
            "user_id": 2,
            "content": "test",
        },
        proposed_by_user_id=2,
        channel_id=3,
        origin_message_id=4,
    )
    assert (
        pending.proposed_by_user_id,
        pending.channel_id,
        pending.origin_message_id,
    ) == (2, 3, 4)
    writer.set_confirmation_message(pending.id, 5)
    assert writer.get_pending(pending.id).confirmation_message_id == 5


def test_schema_has_reflection_and_usage_fields(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    with store.connect() as connection:
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(memes)")
        }
        assert {"usage_count", "last_used_at", "last_referenced_at"} <= columns
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {
            "memory_embeddings",
            "reflection_checkpoints",
            "reflection_observations",
            "reflection_unknown_term_counts",
            "reflection_message_terms",
            "memory_tombstones",
        } <= tables


@pytest.mark.asyncio
async def test_semantic_retrieval_batches_uncached_candidates(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    writer = MemoryWriter(store)
    for term in ("alpha", "beta", "gamma"):
        pending = writer.create_pending(
            guild_id=1,
            memory_type="meme",
            payload={"term": term, "meaning": f"meaning {term}"},
        )
        writer.promote(pending.id)

    batch_calls = []
    single_calls = []

    async def embed(text):
        single_calls.append(text)
        return [1.0, 0.0]

    async def embed_batch(texts):
        batch_calls.append(list(texts))
        return [[1.0, 0.0] for _ in texts]

    retriever = SemanticRetriever(
        store, embed, model_id="openrouter/embed", minimum_score=0.5, embed_batch=embed_batch
    )
    retriever.index_queue = IndexQueue(lambda: False)

    assert await retriever.retrieve(guild_id=1, query="alpha") == ()
    assert len(retriever.index_queue.pending) == 3
    await retriever.index_queue.task
    assert len(batch_calls) == 1
    assert len(batch_calls[0]) == 3
    assert single_calls == []

    hits = await retriever.retrieve(guild_id=1, query="alpha")
    assert len(hits) == 3
    assert len(batch_calls) == 1
    assert single_calls == ["alpha"]

    # Explicit embed_batch=None falls back to single-item indexing.
    assert await retriever.retrieve(
        guild_id=1, query="alpha", model_id="gemini::gemini-embedding-001", embed_batch=None
    ) == ()
    await retriever.index_queue.task
    assert len(single_calls) == 4
    await retriever.index_queue.close()


@pytest.mark.asyncio
async def test_semantic_retriever_honors_custom_timeout_seconds(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    writer = MemoryWriter(store)
    pending = writer.create_pending(
        guild_id=1, memory_type="meme", payload={"term": "delta", "meaning": "test"}
    )
    writer.promote(pending.id)

    async def medium_slow_embed(_text):
        await asyncio.sleep(1.2)
        return [1.0, 0.0]

    fast_timeout = SemanticRetriever(store, medium_slow_embed, model_id="m", timeout_seconds=0.2)
    with store.transaction() as conn:
        conn.execute(
            "INSERT INTO memory_embeddings VALUES('meme', 1, 'm', ?, '2026-01-01T00:00:00Z')",
            ("[1.0, 0.0]",),
        )
    stats_fast = {}
    assert await fast_timeout.retrieve(guild_id=1, query="delta", stats=stats_fast) == ()
    assert stats_fast["fallback"] == "timeout"

    patient_timeout = SemanticRetriever(store, medium_slow_embed, model_id="m", timeout_seconds=2.5)
    stats_ok = {}
    hits = await patient_timeout.retrieve(guild_id=1, query="delta", stats=stats_ok)
    assert len(hits) == 1
    assert "fallback" not in stats_ok
