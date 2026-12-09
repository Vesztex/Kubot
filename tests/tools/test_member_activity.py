"""Persistent activity retention, cross-channel evidence and bounded fallback."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from memory.activity import MemberActivityStore
from memory.store import MemoryStore
from tools.packs import members as mp
from tests.tools.test_members import ctx, msg


@pytest.fixture
def activity(tmp_path):
    return MemberActivityStore(MemoryStore(tmp_path / "activity.sqlite3"))


def record(store, mid, cid=20, uid=2, gid=10, text="hello"):
    store.record(message_id=mid, guild_id=gid, channel_id=cid, author_id=uid,
                 text=text, created_at=datetime(2026, 10, 17, tzinfo=timezone.utc))


def channel(ctx, cid, rows, public=True):
    ch = NS(id=cid, name=f"channel-{cid}", guild=ctx.guild, overwrites={}, last_message_id=0)
    ch.permissions_for = lambda member: NS(view_channel=(public or member.id != 10), read_message_history=True)
    if not public:
        ch.overwrites = {"private": NS(view_channel=False, read_message_history=None)}
    for row in rows:
        row.channel = ch
    ch.last_message_id = max((row.id for row in rows), default=0)
    by_id = {row.id: row for row in rows}

    async def fetch(mid):
        if mid not in by_id:
            raise discord.NotFound(NS(status=404, reason="missing"), "missing")
        return by_id[mid]

    async def history(**kwargs):
        selected = list(rows)
        if "before" in kwargs:
            selected = [row for row in selected if row.id < kwargs["before"].id]
        if "after" in kwargs:
            selected = [row for row in selected if row.id > kwargs["after"].id]
        selected.sort(key=lambda row: row.id, reverse=not kwargs.get("oldest_first", False))
        for row in selected[:kwargs["limit"]]:
            yield row

    ch.fetch_message = AsyncMock(side_effect=fetch)
    ch.history = MagicMock(side_effect=history)
    return ch


def test_retains_last_five_per_member_and_channel(activity):
    for mid in [6, 2, 7, 1, 3, 5, 4]:
        record(activity, mid)
    record(activity, 8, cid=21)
    record(activity, 9, uid=3)
    rows = activity.recent(guild_id=10, author_id=2, channel_ids=[20, 21])
    assert [row["message_id"] for row in rows] == [8, 7, 6, 5, 4, 3]
    assert activity.recent(guild_id=999, author_id=2, channel_ids=[20]) == []
    assert [r["message_id"] for r in activity.recent(guild_id=10, author_id=2, channel_ids=[20], before_id=6)] == [5, 4, 3]


def test_activity_survives_restart_edit_delete_and_reflection_pruning(activity):
    record(activity, 1)
    activity.edit(1, "edited")
    reopened = MemberActivityStore(MemoryStore(activity.store.db_path))
    assert reopened.recent(guild_id=10, author_id=2, channel_ids=[20])[0]["text"] == "edited"
    reopened.delete([1])
    assert reopened.recent(guild_id=10, author_id=2, channel_ids=[20]) == []


def test_v10_upgrade_seeds_observed_history_once(tmp_path):
    path = tmp_path / "upgrade.sqlite3"
    store = MemoryStore(path)
    now_iso = datetime.now(timezone.utc).isoformat()
    with store.transaction() as connection:
        for mid in range(1, 8):
            connection.execute(
                """
                INSERT INTO reflection_observations
                    (message_id, guild_id, channel_id, author_id, text, observed_at, author_is_bot)
                VALUES (?, 10, 20, 2, 'old speech', ?, 0)
                """,
                (mid, now_iso),
            )
        connection.execute(
            """
            INSERT INTO reflection_observations
                (message_id, guild_id, channel_id, author_id, text, observed_at, author_is_bot)
            VALUES (8, 10, 20, 99, 'bot', ?, 1)
            """,
            (now_iso,),
        )
        connection.execute("DROP TABLE member_activity")
        connection.execute("PRAGMA user_version = 10")
    upgraded = MemberActivityStore(MemoryStore(path))
    rows = upgraded.recent(guild_id=10, author_id=2, channel_ids=[20])
    assert [row["message_id"] for row in rows] == [7, 6, 5, 4, 3]
    assert upgraded.recent(guild_id=10, author_id=99, channel_ids=[20]) == []
    assert len(MemberActivityStore(MemoryStore(path)).recent(guild_id=10, author_id=2, channel_ids=[20])) == 5


