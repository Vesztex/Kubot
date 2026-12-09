from types import SimpleNamespace
import pytest
from evaluator import TypingTracker

def _typing_payload(**overrides):
    values = dict(user_id=3, channel_id=20, guild_id=10, member=SimpleNamespace(bot=False))
    values.update(overrides)
    return SimpleNamespace(**values)

def test_typing_tracker_expires_and_clears():
    clock = {'now': 10.0}
    tracker = TypingTracker(ttl_seconds=10, clock=lambda: clock['now'])
    tracker.note(20, 3)
    assert tracker.is_active(20, 3) is True
    assert tracker.any_active(20, (3, 4), ignore=(4,)) is True
    clock['now'] = 20.0
    assert tracker.is_active(20, 3) is False
    tracker.note(20, 3)
    tracker.note(21, 3)
    tracker.clear(20, 3)
    assert tracker.is_active(20, 3) is False
    assert tracker.is_active(21, 3) is True
    tracker.clear()
    assert tracker.is_active(21, 3) is False
