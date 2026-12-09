from datetime import datetime, timezone
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from evaluator import EvaluatorDecision
from kubot.bot import KuBot
from kubot.config import RuntimeConfig


def message(*, uid=2, gid=1, mid=100, content="hello", direct=False, bot=False):
    author = NS(id=uid, display_name="Alice", bot=bot)
    guild = NS(id=gid, emojis=[], stickers=[]) if gid is not None else None
    @asynccontextmanager
    async def typing():
        yield
    channel = NS(id=10, name="general", guild=guild, send=AsyncMock(return_value=NS(id=500)), typing=typing)
    return NS(id=mid, author=author, guild=guild, channel=channel, content=content, mentions=[NS(id=99)] if direct else [],
        attachments=[], stickers=[], reference=None, created_at=datetime.now(timezone.utc),
        reply=AsyncMock(return_value=NS(id=500)), add_reaction=AsyncMock())


@pytest.fixture
def bot(tmp_path, memory_store):
    config = RuntimeConfig.from_env({}, tmp_path / "config.json")
    config.update({"evaluate_mentions": False, "autonomous_enabled": True, "autonomous_channel_ids": [10]}, persist=False)
    llm = NS(complete=AsyncMock(return_value=NS(choices=[NS(message=NS(content="hello back", tool_calls=[]))])), close=AsyncMock())
    client = KuBot(env={"ALLOWED_GUILD_IDS": "1", "ALLOWED_USER_IDS": "2"}, config=config, store=memory_store, llm=llm)
    client._connection.user = NS(id=99)
    return client


@pytest.mark.asyncio
async def test_allowlists_fail_closed_before_recording(bot):
    try:
        for msg in [message(uid=3), message(gid=9), message(uid=3, gid=None), message(bot=True)]:
            await bot.on_message(msg)
        assert bot.store.recent_channel_messages(1, 10) == []
        assert bot.authorized(user_id=2, guild_id=None)
        assert not bot.authorized(user_id=2, guild_id=9)
    finally:
        await bot.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("gid", [1, None])
async def test_mentions_and_dms_reply_in_shadow_mode(bot, gid):
    msg = message(gid=gid, direct=True)
    try:
        await bot.on_message(msg)
        await bot.reply_jobs.wait(10)
        msg.reply.assert_awaited_once()
        assert bot.llm.complete.await_count == 1
        assert len(bot.store.recent_channel_messages(gid or 0, 10)) >= 1
    finally:
        await bot.close()


@pytest.mark.asyncio
async def test_shadow_evaluates_and_emits_without_reply(bot):
    msg = message()
    bot.evaluator.evaluate = AsyncMock(return_value=EvaluatorDecision("reply", "high", "relevant"))
    try:
        await bot.on_message(msg)
        bot.scheduler.cancel(10)
        await bot._evaluate_channel(10, bot.buffer.snapshot(10))
        bot.evaluator.evaluate.assert_awaited_once()
        assert any(event["kind"] == "evaluator_decision" and event["shadow"] for event in bot.events.recent())
        msg.reply.assert_not_awaited()
        msg.channel.send.assert_not_awaited()
        bot.llm.complete.assert_not_awaited()
    finally:
        await bot.close()


@pytest.mark.asyncio
async def test_live_autonomous_governor_and_dedup(bot):
    bot.config.update({"autonomous_shadow_mode": False}, persist=False)
    bot.evaluator.evaluate = AsyncMock(return_value=EvaluatorDecision("reply", "high", "relevant"))
    try:
        msg = message()
        await bot.on_message(msg)
        bot.scheduler.cancel(10)
        await bot._evaluate_channel(10, bot.buffer.snapshot(10))
        await bot.reply_jobs.wait(10)
        msg.channel.send.assert_awaited_once()
        await bot.on_message(msg)
        assert len(bot.store.recent_channel_messages(1, 10)) >= 1
        second = message(mid=101)
        await bot.on_message(second)
        bot.scheduler.cancel(10)
        await bot._evaluate_channel(10, bot.buffer.snapshot(10))
        await bot.reply_jobs.wait(10)
        second.channel.send.assert_not_awaited()
    finally:
        await bot.close()


@pytest.mark.asyncio
async def test_muted_records_without_model_calls_and_closes(bot):
    bot.config.update({"muted": True}, persist=False)
    await bot.on_message(message(direct=True))
    assert len(bot.store.recent_channel_messages(1, 10)) == 1
    bot.llm.complete.assert_not_awaited()
    await bot.close()
    await bot.close()
    bot.llm.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_evaluated_mentions_still_reply_on_silent_decision(bot):
    bot.config.update({"evaluate_mentions": True}, persist=False)
    bot.evaluator.evaluate = AsyncMock(return_value=EvaluatorDecision.silent())
    try:
        msg = message(direct=True)
        await bot.on_message(msg)
        bot.scheduler.cancel(10)
        await bot._evaluate_channel(10, bot.buffer.snapshot(10))
        await bot.reply_jobs.wait(10)
        msg.reply.assert_awaited_once()
    finally:
        await bot.close()


@pytest.mark.asyncio
async def test_later_chatter_does_not_lose_pending_mention(bot):
    bot.config.update({"evaluate_mentions": True, "autonomous_enabled": False}, persist=False)
    bot.evaluator.evaluate = AsyncMock(return_value=EvaluatorDecision.silent())
    try:
        direct = message(direct=True)
        await bot.on_message(direct)
        chatter = message(mid=101, content="another thought")
        await bot.on_message(chatter)
        bot.scheduler.cancel(10)
        await bot._evaluate_channel(10, bot.buffer.snapshot(10))
        await bot.reply_jobs.wait(10)
        direct.reply.assert_awaited_once()
        chatter.reply.assert_not_awaited()
    finally:
        await bot.close()


@pytest.mark.asyncio
async def test_autonomous_disabled_during_generation_prevents_send(bot):
    bot.config.update({"autonomous_shadow_mode": False}, persist=False)
    async def disable(**kwargs):
        bot.config.update({"autonomous_enabled": False}, persist=False)
        return NS(choices=[NS(message=NS(content="should not post", tool_calls=[]))])
    bot.llm.complete.side_effect = disable
    try:
        msg = message()
        await bot._queue_reply(msg, direct=False)
        await bot.reply_jobs.wait(10)
        msg.channel.send.assert_not_awaited()
    finally:
        await bot.close()


@pytest.mark.asyncio
async def test_document_intake_caches_text_without_reply(bot):
    bot.config.update({"autonomous_enabled": False}, persist=False)
    attachment = NS(filename="notes.txt", content_type="text/plain", size=5, read=AsyncMock(return_value=b"hello"))
    msg = message()
    msg.attachments = [attachment]
    try:
        await bot.on_message(msg)
        document = bot.documents.get(10, source_message_id=msg.id, filename="notes.txt")
        assert document.text == "hello"
        assert (await bot._collect_documents(msg))[0] == document
        attachment.read.assert_awaited_once()
        msg.reply.assert_not_awaited()
    finally:
        await bot.close()
