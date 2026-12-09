import asyncio

import pytest

from console.events import EventBus, jsonable_event


def test_event_bus_keeps_recent_and_error_count():
    bus = EventBus(maxlen=3)
    bus.emit("message_seen", summary="a")
    bus.emit("llm_error", summary="boom")
    bus.emit("reply_sent", summary="ok")
    bus.emit("control", summary="mute")
    recent = bus.recent()
    assert len(recent) == 3
    assert recent[0]["kind"] == "llm_error"
    assert bus.error_count_since(60) == 1
    bus.clear()
    assert bus.recent() == []


def test_event_bus_round_trip_restores_recent_events(tmp_path):
    path = tmp_path / "console_events.json"
    first = EventBus(maxlen=3, path=path, save_interval=0)
    first.emit("message_seen", summary="a")
    first.emit("reply_sent", summary="b")
    first.save()

    second = EventBus(maxlen=3, path=path)
    kinds = [event["kind"] for event in second.recent()]
    assert kinds == ["message_seen", "reply_sent"]
    assert second.recent()[0]["summary"] == "a"


def test_event_bus_without_path_does_not_write(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bus = EventBus()
    bus.emit("message_seen", summary="hello")
    bus.save()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_event_bus_close_unblocks_stream():
    bus = EventBus()
    bus.emit("message_seen", summary="hello")
    seen: list[str] = []
    started = asyncio.Event()

    async def reader() -> None:
        agen = bus.stream()
        first = await agen.__anext__()
        seen.append(first["kind"])
        started.set()
        async for event in agen:
            seen.append(event["kind"])

    task = asyncio.create_task(reader())
    await started.wait()
    bus.close()
    await asyncio.wait_for(task, timeout=1)
    assert seen == ["message_seen"]
    assert bus.closed is True


def test_jsonable_event_stringifies_unsafe_ints_but_keeps_bools():
    snowflake = 1401234567890123456
    payload = jsonable_event(
        {
            "channel_id": snowflake,
            "replayed": True,
            "count": 3,
            "nested": {"guild_id": snowflake, "ok": False},
        }
    )
    assert payload["channel_id"] == str(snowflake)
    assert payload["replayed"] is True
    assert payload["count"] == 3
    assert payload["nested"]["guild_id"] == str(snowflake)
    assert payload["nested"]["ok"] is False
