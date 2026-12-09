from evaluator.clarify_cooldown import (
    ClarifyCooldown,
    extract_clarify_terms_from_reason,
    fallback_clarify_key,
)


def test_extract_clarify_terms_from_reason_markers():
    assert extract_clarify_terms_from_reason('unknown:「紙上談兵」') == ("紙上談兵",)
    assert extract_clarify_terms_from_reason('ask about unknown:"foobar"') == ("foobar",)
    assert extract_clarify_terms_from_reason("idle chat") == ()


def test_fallback_clarify_key_is_stable():
    assert fallback_clarify_key("  Hello   World  ") == "hello world"
    assert fallback_clarify_key("") == "ask_clarify"


def test_clarify_cooldown_blocks_same_term_within_window():
    clock = {"now": 0.0}
    cooldown = ClarifyCooldown(cooldown_seconds=60.0, clock=lambda: clock["now"])
    assert cooldown.any_cooling(1, ["紙上談兵"]) is False
    cooldown.mark(1, "紙上談兵")
    assert cooldown.is_cooling(1, "紙上談兵") is True
    assert cooldown.is_cooling(1, "紙上談兵".casefold()) is True
    assert cooldown.is_cooling(2, "紙上談兵") is False
    clock["now"] = 61.0
    assert cooldown.is_cooling(1, "紙上談兵") is False
