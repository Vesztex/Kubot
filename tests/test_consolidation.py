import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from kubot.consolidation import MemoryConsolidationService
from memory.writer import MemoryWriter


def record(store, count=80, guild_id=1, start=1):
    for mid in range(start, start + count):
        store.record_message(guild_id=guild_id, channel_id=10, message_id=mid, author_id=2,
            author_name="Alice", content=f"hello {mid}", channel_name="general")


def test_message_records_are_deduplicated_scoped_and_pruned(memory_store):
    record(memory_store, 3)
    record(memory_store, 1)
    record(memory_store, 1, guild_id=9, start=10)
    assert len(memory_store.recent_channel_messages(1, 10)) == 3
    assert len(memory_store.recent_channel_messages(1, 10, after_id=1)) == 2
    assert memory_store.prune_old_messages(before=datetime.now(timezone.utc) + timedelta(seconds=1)) == 4


@pytest.mark.asyncio
async def test_dual_trigger_durable_cursor_and_manual_run(memory_store):
    now = [20000.]
    call = AsyncMock(return_value='{}')
    service = MemoryConsolidationService(memory_store, model_call=call, clock=lambda: now[0])
    record(memory_store, 79)
    assert not await service.due_consolidation(1)
    record(memory_store, 1, start=80)
    assert await service.due_consolidation(1)
    assert (await service.run_guild(1))["messages"] == 80
    record(memory_store, 80, start=81)
    assert not await service.due_consolidation(1)
    now[0] += 14400
    restarted = MemoryConsolidationService(memory_store, model_call=call, clock=lambda: now[0])
    assert await restarted.due_consolidation(1)
    assert (await restarted.run_guild(1, force=True))["messages"] == 80
    assert (await restarted.run_guild(1, force=True))["status"] == "empty"


@pytest.mark.asyncio
async def test_all_card_kinds_and_profile_updates(memory_store):
    record(memory_store, 1)
    output = {"profiles": [{"user_id": 2, "display_name": "Alice", "traits": ["kind"], "confidence": "high"}],
        "relationships": [{"source_user_id": 2, "target_user_id": 2, "content": "self", "confidence": "high"}],
        "memes": [{"term": "hello", "meaning": "greeting", "confidence": "medium"}],
        "events": [{"title": "meetup", "content": "met", "occurred_at": "2026-12-01T10:00:00+00:00", "confidence": "high"}]}
    call = AsyncMock(return_value=json.dumps(output))
    service = MemoryConsolidationService(memory_store, model_call=call)
    assert (await service.run_guild(1, force=True))["written"] == 4
    writer = MemoryWriter(memory_store)
    assert len(writer.list_pending()) == 1
    record(memory_store, 1, start=2)
    output["profiles"][0]["traits"] = ["curious"]
    call.return_value = json.dumps(output)
    assert (await service.run_guild(1, force=True))["written"] == 1
    with memory_store.connect() as connection:
        latest = connection.execute("SELECT content,version FROM member_profiles ORDER BY version DESC LIMIT 1").fetchone()
        assert latest["version"] == 2 and "curious" in latest["content"]


@pytest.mark.asyncio
async def test_invalid_output_does_not_advance_cursor(memory_store):
    record(memory_store, 1)
    call = AsyncMock(return_value='{"profiles":[{"user_id":999,"confidence":"high"}]}')
    service = MemoryConsolidationService(memory_store, model_call=call)
    with pytest.raises(ValueError):
        await service.run_guild(1, force=True)
    assert service.status(1)["last_message_id"] == 0
    call.return_value = '{"memes":[{"term":"valid","meaning":"ok","confidence":"high"},{"term":"bad","confidence":"high"}]}'
    with pytest.raises(KeyError):
        await service.run_guild(1, force=True)
    with memory_store.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM memes").fetchone()[0] == 0
    assert service.status(1)["last_message_id"] == 0


@pytest.mark.asyncio
async def test_episodes_restart_dedup_delete_and_expiry(memory_store):
    record(memory_store, 2)
    now = [datetime.now(timezone.utc).timestamp()]
    service = MemoryConsolidationService(memory_store, model_call=AsyncMock(return_value='{"summary":"A conversation","topics":["hello"]}'), clock=lambda: now[0])
    assert (await service.run_episodes_for_guild(1))["episodes"] == 1
    episode = service.list_recent_episodes(1)[0]
    assert episode["message_count"] == 2
    assert (await service.run_episodes_for_guild(1))["episodes"] == 0
    assert service.delete_episode(episode["id"])
    record(memory_store, 1, start=3)
    await service.run_episodes_for_guild(1)
    now[0] += 48 * 3600 + 1
    assert service.list_recent_episodes(1) == []
    assert service.prune_expired_episodes() == 1


def test_consolidation_respects_deleted_memory(memory_store):
    writer = MemoryWriter(memory_store)
    payload = {"term": "old", "meaning": "deleted"}
    item = writer.upsert_confirmed(guild_id=1, memory_type="meme", payload=payload)
    writer.operator_forget(guild_id=1, memory_type="meme", record_id=item)
    assert writer.apply_consolidation_batch(1, [("meme", payload, "high")], last_message_id=9, last_run=100) == 0


def test_medium_profile_update_can_be_confirmed(memory_store):
    writer = MemoryWriter(memory_store)
    writer.upsert_confirmed(guild_id=1, memory_type="member_profile", payload={"user_id": 2, "content": "old"})
    writer.apply_consolidation_batch(1, [("member_profile", {"user_id": 2, "content": "new"}, "medium")], last_message_id=1, last_run=100)
    pending = writer.list_pending()[0]
    writer.promote(pending.id)
    with memory_store.connect() as connection:
        assert connection.execute("SELECT content FROM member_profiles ORDER BY version DESC LIMIT 1").fetchone()[0] == "new"
