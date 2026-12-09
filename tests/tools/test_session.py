"""Tests for ToolEpisodeStore TTL."""

import time

from tools.session import ToolEpisodeStore


def test_ttl_and_list_recent():
    store = ToolEpisodeStore(ttl_seconds=1, max_per_channel=10)
    first = store.add(
        guild_id=1,
        channel_id=2,
        tool="echo",
        args_summary="{}",
        result_summary="ok",
        ts=time.time() - 5,
    )
    second = store.add(
        guild_id=1,
        channel_id=2,
        tool="echo",
        args_summary='{"text":"x"}',
        result_summary="x",
    )
    assert store.get(first.id) is None
    assert store.get(second.id) is not None
    recent = store.list_recent(limit=5)
    assert len(recent) == 1
    assert recent[0].id == second.id
    ledger = store.compact_ledger(1, 2)
    assert second.id in ledger
