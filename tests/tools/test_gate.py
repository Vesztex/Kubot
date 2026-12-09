"""Tests for tools.gate."""

from tools.gate import plan_for_message


def test_disabled():
    plan = plan_for_message(
        enabled=False, text="!tool hello", forced_reply=True
    )
    assert plan.need is False
    assert plan.reason == "tools_disabled"


def test_autonomous_blocked_by_default():
    plan = plan_for_message(
        enabled=True,
        text="!tool hello",
        forced_reply=False,
        autonomous=True,
    )
    assert plan.need is False
    assert plan.reason == "autonomous_no_tools"


def test_autonomous_allowed_with_trigger():
    plan = plan_for_message(
        enabled=True,
        text="!tool hello",
        forced_reply=False,
        autonomous=True,
        allow_autonomous=True,
    )
    assert plan.need is True
    assert plan.reason == "autonomous_gate_open"


def test_requires_forced_reply():
    plan = plan_for_message(
        enabled=True, text="!tool hello", forced_reply=False
    )
    assert plan.need is False
    assert plan.reason == "not_forced_reply"


def test_natural_language_needs_no_trigger():
    plan = plan_for_message(
        enabled=True, text="hello ku", forced_reply=True
    )
    assert plan.need is True
    assert plan.reason == "gate_open"


def test_trigger_optional():
    plan = plan_for_message(
        enabled=True,
        text="hello ku",
        forced_reply=True,
        require_trigger=False,
    )
    assert plan.need is True
    assert plan.reason == "gate_open"


def test_trigger_tool_bang():
    plan = plan_for_message(
        enabled=True, text="@Ku !tool ping", forced_reply=True
    )
    assert plan.need is True
    assert "find_member" in plan.tool_names
    assert plan.reason == "gate_open"


def test_legacy_saved_trigger_flag_cannot_reintroduce_phrase_requirement():
    plan = plan_for_message(enabled=True, text="呢隻出咗未？", forced_reply=True, require_trigger=True)
    assert plan.need is True


def test_trigger_chinese():
    plan = plan_for_message(
        enabled=True, text="測試工具 echo 一下", forced_reply=True
    )
    assert plan.need is True
