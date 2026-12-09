from persona.governor import (
    GovernorConfig,
    MemoryReference,
    RateGovernor,
)


def config(**overrides):
    values = {
        "channel_cooldown_seconds": 10,
        "global_cooldown_seconds": 2,
        "channel_rate_limit": 2,
        "channel_rate_window_seconds": 30,
        "global_rate_limit": 3,
        "global_rate_window_seconds": 30,
    }
    values.update(overrides)
    return GovernorConfig(**values)


def test_channel_and_global_cooldowns_are_deterministic():
    governor = RateGovernor(config())
    assert governor.acquire("a", now=100).allowed
    assert governor.check("b", now=101).reason == "global_cooldown"
    assert governor.check("a", now=102).reason == "channel_cooldown"
    assert governor.check("b", now=102).allowed
    assert governor.check("a", now=110).allowed


def test_channel_and_global_sliding_rates():
    governor = RateGovernor(
        config(channel_cooldown_seconds=0, global_cooldown_seconds=0)
    )
    assert governor.acquire("a", now=0).allowed
    assert governor.acquire("a", now=1).allowed
    assert governor.check("a", now=2).reason == "channel_rate_limit"
    assert governor.acquire("b", now=2).allowed
    assert governor.check("c", now=3).reason == "global_rate_limit"
    assert governor.check("a", now=30).allowed


def test_memories_do_not_gate_participation_or_cross_channel_replies():
    governor = RateGovernor(config(channel_cooldown_seconds=0, global_cooldown_seconds=0))
    memory = MemoryReference("inside-joke", last_referenced_at=99, label="同一段記憶")
    assert governor.acquire("a", [memory], now=100).allowed
    assert governor.check("b", [memory], now=101).allowed
    assert "sensitivity_tier" not in MemoryReference.__dataclass_fields__


def test_failed_acquire_does_not_consume_rate_capacity():
    governor = RateGovernor(config(global_cooldown_seconds=0))
    assert governor.acquire("a", now=99).allowed
    assert not governor.acquire("a", now=100).allowed
    assert governor.acquire("b", now=100).allowed


def test_seconds_since_channel_reply_and_release_last():
    governor = RateGovernor(config())
    assert governor.seconds_since_channel_reply("a", now=100) is None
    assert governor.acquire("a", now=100).allowed
    assert governor.seconds_since_channel_reply("a", now=104) == 4
    assert governor.release_last_reply("a")
    assert governor.seconds_since_channel_reply("a", now=104) is None
    assert governor.check("a", now=104).allowed
    assert not governor.release_last_reply("a")


def test_react_cooldown_does_not_spend_speech_slots():
    governor = RateGovernor(config())
    assert governor.acquire_react("a", now=100).allowed
    assert governor.acquire("a", now=105).allowed
    assert governor.check_react("a", now=105).reason == "react_cooldown"
    assert governor.acquire_react("a", now=109).reason == "react_cooldown"
    assert governor.acquire_react("a", now=110).allowed
    assert governor.release_last_react("a")
    assert governor.check_react("a", now=110).allowed
