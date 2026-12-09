"""Tests for tools.runtime and tool execution."""

import asyncio

import pytest

from tools.registry import build_default_registry
from tools.runtime import ToolRuntime


@pytest.mark.asyncio
async def test_registered_and_unknown():
    runtime = ToolRuntime(build_default_registry())
    result = await runtime.execute("find_member", {"text": "hi"})
    assert "guild_context_required" in result

    unknown = await runtime.execute("missing", {})
    assert "unknown_tool" in unknown


@pytest.mark.asyncio
async def test_execute_many_parallel():
    runtime = ToolRuntime(build_default_registry())
    results = await runtime.execute_many(
        [("find_member", {"text": "a"}), ("find_member", {"text": "b"})]
    )
    assert len(results) == 2
    assert all("guild_context_required" in result for result in results)


@pytest.mark.asyncio
async def test_timeout():
    registry = build_default_registry()
    from tools.registry import ToolSpec

    async def slow(**_kwargs):
        await asyncio.sleep(2)
        return {"ok": True}

    registry.register(
        ToolSpec(
            name="slow",
            description="slow",
            parameters={"type": "object", "properties": {}},
            handler=slow,
            timeout_seconds=0.05,
        )
    )
    runtime = ToolRuntime(registry)
    result = await runtime.execute("slow", {})
    assert "timeout" in result
