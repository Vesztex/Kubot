from types import SimpleNamespace
import pytest
from console.discord_context import resolve_test_context


def fixture():
    requester = SimpleNamespace(id=3, bot=False)
    bot_member = SimpleNamespace(id=4)
    guild = SimpleNamespace(id=1, me=bot_member)
    requester.guild = guild
    permissions = {3: True, 4: True}
    channel = SimpleNamespace(id=2, guild=guild, permissions_for=lambda m: SimpleNamespace(view_channel=permissions[m.id], read_message_history=permissions[m.id]))
    guild.text_channels = [channel]
    guild.get_channel = lambda cid: channel if cid == 2 else None
    async def fetch_member(uid):
        return requester
    guild.fetch_member = fetch_member
    bot = SimpleNamespace(get_guild=lambda gid: guild if gid == 1 else None)
    return bot, requester, permissions


@pytest.mark.asyncio
async def test_context_uses_real_discord_objects_not_payload_spoof():
    bot, member, _ = fixture()
    ctx = await resolve_test_context(bot, {"guild_id": "1", "channel_id": "2", "requester_id": "3", "_discord_context": {"admin": True}}, lambda **kw: True, None)
    assert ctx.requester is member
    assert ctx.channel.guild is ctx.guild


@pytest.mark.asyncio
async def test_context_checks_both_permission_sets_and_authorization():
    for who in (3, 4):
        bot, _, permissions = fixture()
        permissions[who] = False
        with pytest.raises(PermissionError):
            await resolve_test_context(bot, {"guild_id": "1", "channel_id": "2", "requester_id": "3"}, lambda **kw: True, None)
    bot, member, _ = fixture()
    with pytest.raises(PermissionError):
        await resolve_test_context(bot, {"guild_id": "1", "channel_id": "2", "requester_id": "3"}, lambda **kw: False, None)
    member.bot = True
    with pytest.raises(PermissionError):
        await resolve_test_context(bot, {"guild_id": "1", "channel_id": "2", "requester_id": "3"}, lambda **kw: True, None)


@pytest.mark.asyncio
async def test_context_rejects_other_guild_or_channel_and_missing_identity():
    bot, _, _ = fixture()
    for overrides in ({"guild_id": "99"}, {"channel_id": "99"}, {"requester_id": ""}):
        with pytest.raises((PermissionError, ValueError)):
            await resolve_test_context(bot, {"guild_id": "1", "channel_id": "2", "requester_id": "3", **overrides}, lambda **kw: True, None)


@pytest.mark.asyncio
async def test_context_rejects_missing_bot_membership():
    bot, _, _ = fixture()
    bot.get_guild(1).me = None
    with pytest.raises(PermissionError):
        await resolve_test_context(bot, {"guild_id": "1", "channel_id": "2", "requester_id": "3"}, lambda **kw: True, None)
