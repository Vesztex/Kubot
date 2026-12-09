import asyncio

import pytest

from evaluator import ChannelMessageBuffer, DebounceScheduler


def test_buffer_is_bounded_and_isolated_per_channel():
    buffer = ChannelMessageBuffer(max_messages=2)

    buffer.add(1, "old", timestamp=1)
    buffer.add(2, "other", timestamp=2)
    buffer.add(1, "middle", timestamp=3)
    buffer.add(1, "new", timestamp=4)

    assert [message.content for message in buffer.snapshot(1, now=4)] == [
        "middle",
        "new",
    ]
    assert [message.content for message in buffer.snapshot(2, now=4)] == [
        "other"
    ]


def test_buffer_prunes_by_age():
    buffer = ChannelMessageBuffer(max_messages=10, max_age_seconds=5)
    buffer.add("channel", "expired", timestamp=2)
    buffer.add("channel", "current", timestamp=8)

    assert [item.content for item in buffer.snapshot("channel", now=8)] == [
        "current"
    ]


@pytest.mark.asyncio
async def test_debounce_replaces_pending_task_and_closes_cleanly():
    buffer = ChannelMessageBuffer()
    calls = []

    async def callback(channel_id, messages):
        calls.append((channel_id, tuple(message.content for message in messages)))

    scheduler = DebounceScheduler(buffer, callback, delay_seconds=0.02)
    buffer.add(1, "one")
    first = scheduler.schedule(1)
    buffer.add(1, "two")
    scheduler.schedule(1)

    await asyncio.sleep(0.04)
    assert first.cancelled()
    assert calls == [(1, ("one", "two"))]
    assert scheduler.pending_count == 0

    buffer.add(2, "never called")
    pending = scheduler.schedule(2)
    await scheduler.close()
    assert pending.cancelled()
    assert scheduler.pending_count == 0
    with pytest.raises(RuntimeError):
        scheduler.schedule(2)


@pytest.mark.asyncio
async def test_debounce_does_not_cancel_inflight_callback():
    buffer = ChannelMessageBuffer()
    started = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def callback(_channel_id, messages):
        calls.append(tuple(message.content for message in messages))
        started.set()
        if len(calls) == 1:
            await release.wait()

    scheduler = DebounceScheduler(buffer, callback, delay_seconds=0.01)
    buffer.add(1, "one")
    first = scheduler.schedule(1)
    await asyncio.wait_for(started.wait(), timeout=1)
    buffer.add(1, "two")
    second = scheduler.schedule(1)
    assert second is first
    assert not first.cancelled()
    started.clear()
    release.set()
    await first
    await asyncio.wait_for(started.wait(), timeout=1)
    assert calls == [("one",), ("one", "two")]
    await scheduler.close()


def test_wait_seconds_caps_at_max_wait():
    clock = {"now": 100.0}
    scheduler = DebounceScheduler(
        ChannelMessageBuffer(),
        lambda *_: None,
        delay_seconds=5,
        max_wait_seconds=15,
        clock=lambda: clock["now"],
    )
    scheduler._window_started[1] = 100.0
    clock["now"] = 112.0
    assert scheduler._wait_seconds(1) == 3.0
    clock["now"] = 115.0
    assert scheduler._wait_seconds(1) == 0.0
    clock["now"] = 120.0
    assert scheduler._wait_seconds(1) == 0.0
    scheduler.max_wait_seconds = 0
    clock["now"] = 112.0
    assert scheduler._wait_seconds(1) == 5.0


def test_wait_seconds_uses_delay_for_then_caps_at_max_wait():
    clock = {"now": 100.0}
    scheduler = DebounceScheduler(
        ChannelMessageBuffer(),
        lambda *_: None,
        delay_seconds=5,
        max_wait_seconds=15,
        delay_for=lambda _channel_id: 2.0,
        clock=lambda: clock["now"],
    )
    scheduler._window_started[1] = 100.0
    assert scheduler._wait_seconds(1) == 2.0
    clock["now"] = 114.0
    assert scheduler._wait_seconds(1) == 1.0
    clock["now"] = 115.0
    assert scheduler._wait_seconds(1) == 0.0


def test_delay_for_failure_falls_back_to_delay_seconds():
    def boom(_channel_id):
        raise RuntimeError("delay_for failed")

    scheduler = DebounceScheduler(
        ChannelMessageBuffer(),
        lambda *_: None,
        delay_seconds=5,
        max_wait_seconds=0,
        delay_for=boom,
    )
    assert scheduler._wait_seconds(1) == 5.0


@pytest.mark.asyncio
async def test_cancel_clears_max_wait_window():
    scheduler = DebounceScheduler(
        ChannelMessageBuffer(),
        lambda *_: None,
        delay_seconds=5,
        max_wait_seconds=15,
    )
    scheduler.schedule(1)
    assert 1 in scheduler._window_started
    assert scheduler.cancel(1) is True
    assert 1 not in scheduler._window_started
    await scheduler.close()


@pytest.mark.asyncio
async def test_max_wait_fires_while_events_keep_arriving():
    buffer = ChannelMessageBuffer()
    calls = []

    async def callback(channel_id, messages):
        calls.append((channel_id, tuple(message.content for message in messages)))

    scheduler = DebounceScheduler(
        buffer, callback, delay_seconds=0.05, max_wait_seconds=0.08
    )
    buffer.add(1, "one")
    scheduler.schedule(1)
    await asyncio.sleep(0.03)
    buffer.add(1, "two")
    scheduler.schedule(1)
    await asyncio.sleep(0.03)
    buffer.add(1, "three")
    scheduler.schedule(1)
    await asyncio.sleep(0.04)
    assert calls == [(1, ("one", "two", "three"))]
    await scheduler.close()


@pytest.mark.asyncio
async def test_extend_if_pending_resets_trailing_delay_without_opening_window():
    buffer = ChannelMessageBuffer()
    calls = []
    clock = {"now": 100.0}

    async def callback(channel_id, messages):
        calls.append((channel_id, tuple(message.content for message in messages)))

    scheduler = DebounceScheduler(
        buffer,
        callback,
        delay_seconds=0.04,
        max_wait_seconds=15,
        clock=lambda: clock["now"],
    )
    assert scheduler.extend_if_pending(1) is False
    buffer.add(1, "one")
    first = scheduler.schedule(1)
    started = scheduler._window_started[1]
    await asyncio.sleep(0.02)
    assert scheduler.extend_if_pending(1) is True
    assert scheduler._window_started[1] == started
    await asyncio.sleep(0)
    assert first.cancelled()
    await asyncio.sleep(0.03)
    assert calls == []
    await asyncio.sleep(0.03)
    assert calls == [(1, ("one",))]
    await scheduler.close()


@pytest.mark.asyncio
async def test_extend_if_pending_is_noop_while_callback_is_inflight():
    buffer = ChannelMessageBuffer()
    started = asyncio.Event()
    release = asyncio.Event()

    async def callback(_channel_id, _messages):
        started.set()
        await release.wait()

    scheduler = DebounceScheduler(buffer, callback, delay_seconds=0.01)
    buffer.add(1, "one")
    first = scheduler.schedule(1)
    await asyncio.wait_for(started.wait(), timeout=1)
    assert scheduler.extend_if_pending(1) is False
    assert not first.cancelled()
    release.set()
    await first
    await scheduler.close()


@pytest.mark.asyncio
async def test_hold_while_stretches_quiet_period_until_max_wait():
    buffer = ChannelMessageBuffer()
    calls = []
    holding = {"value": True}

    async def callback(channel_id, messages):
        calls.append((channel_id, tuple(message.content for message in messages)))

    scheduler = DebounceScheduler(
        buffer,
        callback,
        delay_seconds=0.03,
        max_wait_seconds=0.09,
        hold_while=lambda _channel_id: holding["value"],
    )
    buffer.add(1, "one")
    scheduler.schedule(1)
    await asyncio.sleep(0.05)
    assert calls == []
    await asyncio.sleep(0.07)
    assert calls == [(1, ("one",))]
    await scheduler.close()


@pytest.mark.asyncio
async def test_hold_while_stops_when_typing_clears():
    buffer = ChannelMessageBuffer()
    calls = []
    holding = {"value": True}

    async def callback(channel_id, messages):
        calls.append((channel_id, tuple(message.content for message in messages)))

    scheduler = DebounceScheduler(
        buffer,
        callback,
        delay_seconds=0.03,
        max_wait_seconds=1.0,
        hold_while=lambda _channel_id: holding["value"],
    )
    buffer.add(1, "one")
    scheduler.schedule(1)
    await asyncio.sleep(0.04)
    assert calls == []
    holding["value"] = False
    await asyncio.sleep(0.05)
    assert calls == [(1, ("one",))]
    await scheduler.close()


def test_hold_budget_is_zero_when_max_wait_disabled():
    scheduler = DebounceScheduler(
        ChannelMessageBuffer(),
        lambda *_: None,
        delay_seconds=5,
        max_wait_seconds=0,
    )
    scheduler._window_started[1] = 100.0
    assert scheduler._hold_budget(1) == 0.0


@pytest.mark.asyncio
async def test_delay_for_hold_while_still_stretches_until_max_wait():
    buffer = ChannelMessageBuffer()
    calls = []
    holding = {"value": True}

    async def callback(channel_id, messages):
        calls.append((channel_id, tuple(message.content for message in messages)))

    scheduler = DebounceScheduler(
        buffer,
        callback,
        delay_seconds=5,
        max_wait_seconds=0.09,
        delay_for=lambda _channel_id: 0.03,
        hold_while=lambda _channel_id: holding["value"],
    )
    buffer.add(1, "one")
    scheduler.schedule(1)
    await asyncio.sleep(0.05)
    assert calls == []
    await asyncio.sleep(0.07)
    assert calls == [(1, ("one",))]
    await scheduler.close()
