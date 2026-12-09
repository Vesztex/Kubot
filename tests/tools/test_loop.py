"""Tests for OpenRouter tool loop with a mock client."""

from types import SimpleNamespace

import pytest

from tools.loop import run_openrouter_tool_loop
from tools.registry import build_default_registry
from tools.runtime import ToolRuntime
from tools.session import ToolEpisodeStore


class _FakeCompletions:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


class _FakeClient:
    def __init__(self, responses):
        self.chat = SimpleNamespace(completions=_FakeCompletions(responses))


def _assistant(content=None, tool_calls=None):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content, tool_calls=tool_calls)
            )
        ]
    )


@pytest.mark.asyncio
async def test_loop_calls_find_member_then_answers():
    tool_call = SimpleNamespace(
        id="call_1",
        function=SimpleNamespace(
            name="find_member", arguments='{"text":"hello tools"}'
        ),
    )
    client = _FakeClient(
        [
            _assistant(tool_calls=[tool_call]),
            _assistant(content="回聲：hello tools"),
        ]
    )
    store = ToolEpisodeStore(ttl_seconds=600)
    runtime = ToolRuntime(build_default_registry())
    result = await run_openrouter_tool_loop(
        openai_client=client,
        model="test-model",
        system_instruction="sys",
        final_payload="!tool hello",
        media_files=None,
        runtime=runtime,
        store=store,
        tool_names=["find_member"],
        max_rounds=1,
        guild_id=10,
        channel_id=20,
    )
    assert result.text == "回聲：hello tools"
    assert len(result.calls) == 1
    assert result.calls[0]["tool"] == "find_member"
    assert store.list_channel(10, 20)
    assert "tools" in client.chat.completions.calls[0]
    assert "tools" not in client.chat.completions.calls[1]


@pytest.mark.asyncio
async def test_loop_no_tool_call():
    client = _FakeClient([_assistant(content="純文字")])
    result = await run_openrouter_tool_loop(
        openai_client=client,
        model="test-model",
        system_instruction="sys",
        final_payload="hi",
        media_files=None,
        runtime=ToolRuntime(build_default_registry()),
        store=ToolEpisodeStore(),
        tool_names=["find_member"],
        max_rounds=1,
        guild_id=None,
        channel_id=1,
    )
    assert result.text == "純文字"
    assert result.calls == []


@pytest.mark.asyncio
async def test_loop_handles_empty_choices_safely():
    client = _FakeClient([SimpleNamespace(choices=[])])
    result = await run_openrouter_tool_loop(
        openai_client=client,
        model="test-model",
        system_instruction="sys",
        final_payload="hi",
        media_files=None,
        runtime=ToolRuntime(build_default_registry()),
        store=ToolEpisodeStore(),
        tool_names=["find_member"],
        max_rounds=1,
        guild_id=None,
        channel_id=1,
    )
    assert result.text == ""
    assert result.calls == []
