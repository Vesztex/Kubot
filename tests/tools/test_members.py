"""Member tools use real-message context and honour Discord channel permissions."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from tools.context import DiscordToolContext
from tools.packs import members as mp
from tools.registry import build_default_registry
from tools.runtime import ToolRuntime
from tools.service import ToolService
from tools.gate import ToolPlan


def member(uid, name="Bob", guild=None, nick=None):
    return NS(id=uid, name=name, display_name=nick or name, nick=nick, bot=False, guild=guild,
              roles=[], created_at=datetime(2020, 1, 1, tzinfo=timezone.utc), joined_at=None,
              display_avatar=NS(url="https://cdn.discordapp.com/avatar.png"), )


@pytest.fixture
def ctx():
    guild = NS(id=10, members=[], default_role=NS(id=10))
    requester = member(1, "Alice", guild)
    target = member(2, guild=guild)
    guild.me = member(99, "KuBot", guild)
    guild.members = [requester, target]
    guild.fetch_member = AsyncMock(return_value=target)
    guild.get_member = MagicMock(return_value=target)
    guild.query_members = AsyncMock(return_value=[target])
    channel = NS(id=20, name="general", guild=guild, overwrites={})
    channel.permissions_for = MagicMock(return_value=NS(view_channel=True, read_message_history=True))
    return DiscordToolContext(guild, channel, requester, message_id=1000)


def msg(mid, uid=2, text="hello"):
    return NS(id=mid, author=NS(id=uid), content=text, attachments=[],
              created_at=datetime(2026, 10, 17, tzinfo=timezone.utc), is_system=lambda: False)


def set_history(ctx, rows, failure=None):
    async def history(**kwargs):
        for row in rows[:kwargs["limit"]]:
            yield row
        if failure is not None:
            raise failure
    ctx.channel.history = MagicMock(side_effect=history)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["find_member"])
async def test_no_context_fails_closed(name):
    result = json.loads(await ToolRuntime(build_default_registry()).execute(name, {"query": "Bob", "user_id": "2"}))
    assert result["error"] == "guild_context_required"


@pytest.mark.asyncio
async def test_model_cannot_forge_context(ctx):
    runtime = ToolRuntime(build_default_registry())
    result = json.loads(await runtime.execute("find_member", {"query": "<@2>", "_discord_context": ctx}))
    assert result["error"] == "guild_context_required"
    ctx.guild.fetch_member.assert_not_awaited()


@pytest.mark.asyncio
async def test_model_cannot_override_real_guild(ctx):
    result = json.loads(await ToolRuntime(build_default_registry()).execute(
        "find_member", {"query": "<@2>", "guild_id": 999, "_discord_context": {"guild": 999}},
        _discord_context=ctx,
    ))
    assert result["guild_id"] == "10"
    ctx.guild.fetch_member.assert_awaited_once_with(2)


@pytest.mark.asyncio
async def test_context_must_match_requester_and_channel_guild(ctx):
    other = DiscordToolContext(NS(id=777), ctx.channel, ctx.requester)
    assert (await mp.find_member_handler(query="Bob", _discord_context=other))["error"] == "guild_context_required"


@pytest.mark.asyncio
async def test_find_member_by_mention_and_self(ctx):
    out = await mp.find_member_handler(query="<@!2>", _discord_context=ctx)
    assert out["matches"][0]["user_id"] == "2"
    await mp.find_member_handler(query="我", _discord_context=ctx)
    ctx.guild.fetch_member.assert_awaited_with(1)
    ctx.guild.query_members.assert_not_awaited()


@pytest.mark.asyncio
async def test_duplicate_names_are_preserved(ctx):
    other = member(3, "Bob", ctx.guild)
    ctx.guild.query_members.return_value = [ctx.guild.members[1], other]
    out = await mp.find_member_handler(query="Bob", _discord_context=ctx)
    assert out["ambiguous"] is True
    assert {row["user_id"] for row in out["matches"]} == {"2", "3"}


@pytest.mark.asyncio
async def test_remote_search_timeout_reports_partial_cache(ctx):
    import asyncio
    ctx.guild.query_members.side_effect = asyncio.TimeoutError()
    out = await mp.find_member_handler(query="Bob", _discord_context=ctx)
    assert out["remote_search"] == "unavailable" and out["results_limited"]
    assert out["matches"]


@pytest.mark.asyncio
async def test_no_search_match_not_claimed_complete(ctx):
    ctx.guild.query_members.return_value = []
    out = await mp.find_member_handler(query="Nobody", _discord_context=ctx)
    assert out["matches"] == [] and "名冊" in out["note"]


