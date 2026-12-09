"""Tests for tools.packs.web_search (mocked Tavily)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from tools.packs import web_search as ws
from tools.registry import build_default_registry
from tools.runtime import ToolRuntime


class _FakeResp:
    def __init__(self, status: int, body: Any):
        self.status = status
        self._body = body

    async def text(self) -> str:
        if isinstance(self._body, str):
            return self._body
        import json

        return json.dumps(self._body)

    async def __aenter__(self) -> _FakeResp:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None


class _FakeSession:
    def __init__(self, resp: _FakeResp):
        self._resp = resp
        self.post = MagicMock(return_value=resp)

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None


@pytest.mark.asyncio
async def test_registry_includes_web_search():
    names = build_default_registry().names()
    assert set(names) == {"web_search", "web_read", "find_member"}
    assert "web_search" in names


@pytest.mark.asyncio
async def test_empty_query():
    out = await ws.web_search_handler(query="  ", environ={"TAVILY_API_KEY": "k"})
    assert out["error"] == "invalid_query"


@pytest.mark.asyncio
async def test_missing_api_key():
    out = await ws.web_search_handler(query="hello", environ={})
    assert out["error"] == "tavily_not_configured"


@pytest.mark.asyncio
async def test_happy_path_shaping():
    payload = {
        "answer": "A" * 600,
        "results": [
            {
                "title": "Example",
                "url": "https://example.com",
                "content": "B" * 500,
            },
            {
                "title": "Second",
                "url": "https://example.org",
                "content": "short",
            },
        ],
    }
    session = _FakeSession(_FakeResp(200, payload))
    out = await ws.web_search_handler(
        query="test q",
        max_results=2,
        session=session,
        environ={"TAVILY_API_KEY": "secret"},
    )
    assert out["query"] == "test q"
    assert "answer" in out
    assert out["answer"].endswith("…")
    assert len(out["results"]) == 2
    assert out["results"][0]["url"] == "https://example.com"
    assert out["results"][0]["content"].endswith("…")
    assert out["results"][1]["content"] == "short"
    session.post.assert_called_once()
    call_kwargs = session.post.call_args
    body = call_kwargs.kwargs.get("json") or call_kwargs[1].get("json")
    assert body["api_key"] == "secret"
    assert body["query"] == "test q"
    assert body["max_results"] == 2
    assert body["include_answer"] is True


@pytest.mark.asyncio
async def test_http_error():
    session = _FakeSession(_FakeResp(401, {"detail": "unauthorized"}))
    out = await ws.web_search_handler(
        query="x",
        session=session,
        environ={"TAVILY_API_KEY": "bad"},
    )
    assert out["error"] == "tavily_http_error"
    assert out["status"] == 401


@pytest.mark.asyncio
async def test_bad_json_response():
    session = _FakeSession(_FakeResp(200, "not-json{"))
    out = await ws.web_search_handler(
        query="x",
        session=session,
        environ={"TAVILY_API_KEY": "k"},
    )
    assert out["error"] == "tavily_bad_response"


@pytest.mark.asyncio
async def test_max_results_clamp():
    assert ws._clamp_max_results(0, 5) == 1
    assert ws._clamp_max_results(99, 5) == 8
    assert ws._clamp_max_results("3", 5) == 3
    assert ws._clamp_max_results("nope", 5) == 5

    session = _FakeSession(_FakeResp(200, {"results": []}))
    await ws.web_search_handler(
        query="x",
        max_results=100,
        session=session,
        environ={"TAVILY_API_KEY": "k"},
    )
    body = session.post.call_args.kwargs["json"]
    assert body["max_results"] == 8


@pytest.mark.asyncio
async def test_runtime_missing_key_via_registry():
    runtime = ToolRuntime(build_default_registry())
    with patch.dict("os.environ", {"TAVILY_API_KEY": ""}, clear=False):
        # Ensure key is empty for this process env snapshot used by handler
        with patch(
            "tools.packs.web_search.os.environ",
            {"TAVILY_API_KEY": ""},
        ):
            result = await runtime.execute("web_search", {"query": "hi"})
    assert "tavily_not_configured" in result
