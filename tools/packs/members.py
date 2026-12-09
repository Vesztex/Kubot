"""Guild-scoped member lookup with caller-bound Discord permissions."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from typing import Any

import discord

from tools.context import DiscordToolContext
from tools.registry import ToolSpec


def _error(code: str) -> dict[str, Any]:
    return {"error": code, "instruction": "只根據查詢結果回答；無權限、找不到或資料不完整時明確告知，不猜成員資料。"}


def _id(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    mention = re.fullmatch(r"<@!?(\d+)>", text)
    if mention:
        text = mention.group(1)
    return int(text) if re.fullmatch(r"[0-9]{1,20}", text) and 0 < int(text) < 2**64 else None


def _can_read(channel: Any, member: Any, *, history: bool = False) -> bool:
    if member is None:
        return False
    try:
        permissions = channel.permissions_for(member)
        return bool(permissions.view_channel and (not history or permissions.read_message_history))
    except (AttributeError, TypeError):
        return False


def _public_channel(channel: Any, guild: Any) -> bool:
    """Only disclose a different channel when no member/role visibility deny exists."""
    if not _can_read(channel, getattr(guild, "default_role", None)):
        return False
    for overwrite in getattr(channel, "overwrites", {}).values():
        if getattr(overwrite, "view_channel", None) is False:
            return False
    return True


def _context(value: Any) -> DiscordToolContext | None:
    if not isinstance(value, DiscordToolContext) or value.guild is None:
        return None
    gid = getattr(value.guild, "id", None)
    if gid is None or getattr(getattr(value.channel, "guild", None), "id", None) != gid:
        return None
    if getattr(getattr(value.requester, "guild", None), "id", None) != gid:
        return None
    if not _can_read(value.channel, value.requester) or not _can_read(value.channel, getattr(value.guild, "me", None)):
        return None
    return value


def _timestamp(value: Any) -> str | None:
    return value.astimezone(timezone.utc).isoformat() if isinstance(value, datetime) and value.tzinfo is not None else None


def _member_row(member: Any) -> dict[str, Any]:
    return {
        "user_id": str(member.id),
        "username": str(getattr(member, "name", ""))[:80],
        "display_name": str(getattr(member, "display_name", ""))[:80],
        "nickname": str(member.nick)[:80] if getattr(member, "nick", None) else None,
        "is_bot": bool(getattr(member, "bot", False)),
    }


async def _fetch_member(ctx: DiscordToolContext, uid: int) -> Any:
    # Fetch a single member without requiring a full guild member cache or intent.
    return await asyncio.wait_for(ctx.guild.fetch_member(uid), timeout=5)


async def find_member_handler(
    *, query: str = "", _discord_context: Any = None, **_kwargs: Any
) -> dict[str, Any]:
    ctx = _context(_discord_context)
    if ctx is None:
        return _error("guild_context_required")
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 80:
        return _error("invalid_query")
    query = query.strip()
    uid = getattr(ctx.requester, "id", None) if query.casefold() in {"我", "自己", "me", "myself"} else _id(query)
    if uid is not None:
        try:
            member = await _fetch_member(ctx, uid)
        except discord.NotFound:
            return _error("member_not_found")
        except (discord.HTTPException, asyncio.TimeoutError):
            return _error("member_lookup_unavailable")
        return {"guild_id": str(ctx.guild.id), "matches": [_member_row(member)], "ambiguous": False}
    needle = query.lstrip("@").casefold()
    if not needle:
        return _error("invalid_query")
    candidates = {}
    for member in getattr(ctx.guild, "members", ()):
        names = (getattr(member, "name", ""), getattr(member, "display_name", ""), getattr(member, "nick", ""))
        if any(needle in str(name or "").casefold() for name in names):
            candidates[member.id] = member
    remote_status = "ok"
    try:
        # Non-empty prefix query; no full-member-list or presence request.
        found = await asyncio.wait_for(ctx.guild.query_members(query=query.lstrip("@"), limit=25, cache=False), timeout=5)
        candidates.update((member.id, member) for member in found)
        if len(found) >= 25:
            remote_status = "limited"
    except (discord.HTTPException, discord.ClientException, asyncio.TimeoutError):
        remote_status = "unavailable"
    members = sorted(candidates.values(), key=lambda member: (
        not any(needle == str(name or "").casefold() for name in (member.name, member.display_name, getattr(member, "nick", None))),
        str(member.id),
    ))
    return {
        "guild_id": str(ctx.guild.id), "matches": [_member_row(member) for member in members[:8]],
        "ambiguous": len(members) > 1, "remote_search": remote_status,
        "results_limited": len(members) > 8 or remote_status != "ok",
        "note": "僅目前伺服器；快取支援包含字串，遠端搜尋為名稱／暱稱前綴，並非完整名冊。重名要列候選並問清楚，不能自行挑第一個。無結果不證明成員不存在，可要求 @提及或 ID。",
    }


FIND_MEMBER_SPEC = ToolSpec(
    name="find_member", description="Find a visible server member by name or ID.",
    parameters={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"], "additionalProperties": False},
    handler=find_member_handler,
)
MEMBER_TOOL_SPECS = [FIND_MEMBER_SPEC]
