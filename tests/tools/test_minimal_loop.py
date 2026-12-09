import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from kubot.config import RuntimeConfig
from kubot.document_extract import ExtractedDocument
from tools.loop import run_tool_loop
from tools.packs.web_read import web_read_handler
from tools.registry import build_default_registry
from tools.runtime import ToolRuntime


def answer(*calls, text=None, **extra):
    return NS(choices=[NS(message=NS(content=text, tool_calls=list(calls), **extra))])


@pytest.mark.asyncio
async def test_unified_loop_bounds_calls_and_preserves_gemini_signature():
    call = NS(id="one", function=NS(name="find_member", arguments='{"query":"Alice"}'))
    llm = NS(complete=AsyncMock(side_effect=[answer(call, gemini_parts=[{"thoughtSignature": "opaque", "functionCall": {"name": "find_member", "args": {"query": "Alice"}}}], gemini_model="cloud/gemini-3.8-flash"), answer(text="done")]))
    runtime = ToolRuntime(build_default_registry())
    runtime.execute = AsyncMock(return_value='{"matches":[]}')
    assert await run_tool_loop(llm, model="gemini::cloud/gemini-3.8-flash", messages=[], runtime=runtime, max_rounds=1) == "done"
    turns = llm.complete.call_args.kwargs["messages"]
    assert turns[0]["_gemini_parts"][0]["thoughtSignature"] == "opaque"
    assert turns[1]["role"] == "tool" and turns[1]["tool_call_id"] == "one"
    assert llm.complete.call_args.kwargs["tools"] is None


@pytest.mark.asyncio
async def test_unified_loop_rejects_malformed_arguments_and_obeys_disabled_config():
    call = NS(id="one", function=NS(name="find_member", arguments='broken'))
    llm = NS(complete=AsyncMock(side_effect=[answer(call), answer(text="done")]))
    runtime = ToolRuntime(build_default_registry(), config=RuntimeConfig())
    assert json.loads(await runtime.execute("web_search", {"query": "hello"}))["error"] == "tools_disabled"
    await run_tool_loop(llm, model="test", messages=[], runtime=runtime)
    turns = llm.complete.call_args.kwargs["messages"]
    assert "invalid_arguments" in turns[-1]["content"]


@pytest.mark.asyncio
async def test_web_read_uses_shared_url_reader(monkeypatch):
    read = AsyncMock(return_value=ExtractedDocument(filename="test", text="article", source_url="https://example.com"))
    monkeypatch.setattr("tools.packs.web_read.unfurl_url", read)
    assert (await web_read_handler(url="https://example.com"))["text"] == "article"
    read.assert_awaited_once()
