from types import SimpleNamespace

from evaluator.direct_limit import DirectReplyLimiter


def _message(content, *, user=1, channel=10, attachments=(), reference=None):
    return SimpleNamespace(
        content=content,
        author=SimpleNamespace(id=user),
        channel=SimpleNamespace(id=channel),
        attachments=attachments,
        reference=SimpleNamespace(message_id=reference),
    )


def test_duplicates_across_people_ignore_bot_mention_and_cosmetic_changes():
    limiter = DirectReplyLimiter()
    first = _message("<@9> 快啲出嚟 <@123>")
    repeat = _message("＠KuBot　快啲出嚟！！！ <@123>\u200b", user=2)
    assert limiter.check_and_record(first, bot_id=9, aliases=("KuBot",)) is None
    assert (
        limiter.check_and_record(
            repeat,
            bot_id=9,
            aliases=("KuBot",),
        )
        == "direct_duplicate"
    )


def test_duplicate_window_expires_without_rejected_attempts_extending_it():
    clock = [0.0]
    limiter = DirectReplyLimiter(clock=lambda: clock[0])
    message = _message("<@9>")
    assert limiter.check_and_record(message, bot_id=9) is None
    clock[0] = 29.99
    assert limiter.check_and_record(message, bot_id=9) == "direct_duplicate"
    clock[0] = 30.0
    assert limiter.check_and_record(message, bot_id=9) is None
    assert len(limiter._recent) == 1


def test_user_limit_spans_channels_and_expires_at_window_boundary():
    clock = [0.0]
    limiter = DirectReplyLimiter(clock=lambda: clock[0])
    for channel in range(3):
        assert limiter.check_and_record(_message("hello", channel=channel)) is None
    clock[0] = 14.99
    assert (
        limiter.check_and_record(
            _message("different", channel=3),
        )
        == "direct_user_rate_limit"
    )
    clock[0] = 15.0
    assert limiter.check_and_record(_message("different", channel=3)) is None


def test_channel_limit_stops_different_people_using_different_text():
    limiter = DirectReplyLimiter()
    for user in range(6):
        assert limiter.check_and_record(_message(str(user), user=user)) is None
    assert (
        limiter.check_and_record(
            _message("new text", user=7),
        )
        == "direct_channel_rate_limit"
    )
    assert limiter.check_and_record(_message("new text", user=7, channel=11)) is None


def test_duplicates_are_channel_scoped_and_other_mention_targets_are_preserved():
    limiter = DirectReplyLimiter()
    assert limiter.check_and_record(_message("<@9> 問 <@123>"), bot_id=9) is None
    assert limiter.check_and_record(_message("<@9> 問 <@456>"), bot_id=9) is None
    assert (
        limiter.check_and_record(
            _message("<@9> 問 <@123>", channel=11),
            bot_id=9,
        )
        is None
    )


def test_same_caption_with_new_media_or_reply_context_is_a_new_request():
    for kind in ("attachments", "stickers", "reference"):
        limiter = DirectReplyLimiter()
        for item_id in (100, 200):
            message = _message("解釋一下")
            if kind == "reference":
                message.reference.message_id = item_id
            else:
                setattr(message, kind, (SimpleNamespace(id=item_id),))
            assert limiter.check_and_record(message) is None
        assert limiter.check_and_record(message) == "direct_duplicate"


def test_different_emoji_remain_distinct():
    limiter = DirectReplyLimiter()
    assert limiter.check_and_record(_message("解釋 😀")) is None
    assert limiter.check_and_record(_message("解釋 😭")) is None
