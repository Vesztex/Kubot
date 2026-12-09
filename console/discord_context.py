"""Resolve an explicitly selected console test identity using Discord's objects."""
import asyncio
from typing import Any, Callable, Mapping
import discord
from tools.context import DiscordToolContext


async def resolve_test_context(bot: Any, payload: Mapping[str, Any], authorize: Callable[..., bool], activity_store: Any) -> DiscordToolContext:
    try:
        gid, cid, uid = (int(str(payload.get(key) or "")) for key in ("guild_id", "channel_id", "requester_id"))
    except ValueError:
        raise ValueError("請選定伺服器、文字頻道及發問者")
    if not authorize(guild_id=gid, user_id=uid):
        raise PermissionError("此發問者或伺服器不在授權範圍")
    guild = bot.get_guild(gid)
    channel = guild.get_channel(cid) if guild else None
    if guild is None or channel is None or channel not in guild.text_channels:
        raise PermissionError("無法使用所選伺服器或文字頻道")
    try:
        requester = await asyncio.wait_for(guild.fetch_member(uid), timeout=5)
    except (discord.HTTPException, asyncio.TimeoutError):
        raise PermissionError("無法確認發問者的 Discord 成員資格")
    if requester.bot:
        raise PermissionError("請選擇人類成員作為發問者")
    for member in (requester, guild.me):
        if member is None:
            raise PermissionError("無法確認 KuBot 的伺服器成員資格，請稍後重試")
        permissions = channel.permissions_for(member)
        if not permissions.view_channel or not permissions.read_message_history:
            raise PermissionError("KuBot 與發問者均須能查看頻道及歷史訊息")
    return DiscordToolContext(guild=guild, channel=channel, requester=requester, activity_store=activity_store)
