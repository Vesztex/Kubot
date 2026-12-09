"""Web search via Tavily Search API."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Mapping

import aiohttp

from tools.registry import ToolSpec

_TAVILY_URL = "https://api.tavily.com/search"
_DEFAULT_MAX_RESULTS = 5
_MIN_RESULTS = 1
_MAX_RESULTS = 8
_CONTENT_CHARS = 400
_ANSWER_CHARS = 500


def _clamp_max_results(value: Any, default: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(_MIN_RESULTS, min(_MAX_RESULTS, n))


def _default_max_results(environ: Mapping[str, str] | None = None) -> int:
    env = environ if environ is not None else os.environ
    raw = env.get("TAVILY_MAX_RESULTS", str(_DEFAULT_MAX_RESULTS))
    return _clamp_max_results(raw, _DEFAULT_MAX_RESULTS)


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _shape_payload(
    *,
    query: str,
    data: dict[str, Any],
    max_results: int,
) -> dict[str, Any]:
    raw_results = data.get("results")
    if not isinstance(raw_results, list):
        raw_results = []

    results: list[dict[str, str]] = []
    for item in raw_results[:max_results]:
        if not isinstance(item, dict):
            continue
        title = _truncate(str(item.get("title") or ""), 200)
        url = str(item.get("url") or "")
        content = _truncate(str(item.get("content") or ""), _CONTENT_CHARS)
        if not title and not url and not content:
            continue
        results.append({"title": title, "url": url, "content": content})

    out: dict[str, Any] = {"query": query, "results": results}
    answer = data.get("answer")
    if isinstance(answer, str) and answer.strip():
        out["answer"] = _truncate(answer.strip(), _ANSWER_CHARS)
    return out


async def tavily_search(
    *,
    query: str,
    api_key: str,
    max_results: int,
    session: aiohttp.ClientSession | None = None,
) -> dict[str, Any]:
    """Call Tavily and return a shaped payload or structured error dict."""
    body = {
        "api_key": api_key,
        "query": query,
        "max_results": max_results,
        "search_depth": "basic",
        "include_answer": True,
    }

    async def _post(sess: aiohttp.ClientSession) -> dict[str, Any]:
        try:
            async with sess.post(
                _TAVILY_URL, json=body, timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                text = await resp.text()
                if resp.status >= 400:
                    return {
                        "error": "tavily_http_error",
                        "status": resp.status,
                        "detail": _truncate(text, 300),
                    }
                try:
                    data = json.loads(text) if text else None
                except json.JSONDecodeError:
                    return {
                        "error": "tavily_bad_response",
                        "detail": _truncate(text, 300),
                    }
                if not isinstance(data, dict):
                    return {
                        "error": "tavily_bad_response",
                        "detail": "response is not an object",
                    }
                return _shape_payload(
                    query=query, data=data, max_results=max_results
                )
        except asyncio.TimeoutError:
            return {
                "error": "tavily_timeout",
                "detail": "request timed out",
            }
        except aiohttp.ClientError as exc:
            return {
                "error": "tavily_http_error",
                "detail": _truncate(str(exc), 300),
            }

    if session is not None:
        return await _post(session)

    async with aiohttp.ClientSession() as owned:
        return await _post(owned)


async def web_search_handler(
    *,
    query: str = "",
    max_results: Any = None,
    session: aiohttp.ClientSession | None = None,
    environ: Mapping[str, str] | None = None,
    **_kwargs: Any,
) -> dict[str, Any]:
    q = str(query or "").strip()
    if not q:
        return {"error": "invalid_query", "detail": "query is empty"}

    env = environ if environ is not None else os.environ
    api_key = (env.get("TAVILY_API_KEY") or "").strip()
    if not api_key:
        return {"error": "tavily_not_configured"}

    default_n = _default_max_results(env)
    n = (
        default_n
        if max_results is None
        else _clamp_max_results(max_results, default_n)
    )
    return await tavily_search(
        query=q,
        api_key=api_key,
        max_results=n,
        session=session,
    )


WEB_SEARCH_SPEC = ToolSpec(
    name="web_search",
    description=(
        "透過 Tavily 搜尋即時網頁，查證事實、新聞或需要查證的內容。"
        "依語境的資訊需要自行選擇，包含普通聊天；無需口令或特定句子，已有足夠內容不重查。"
        "引用結果中的 URL，不要虛構連結。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Search query in the user's language.",
            },
            "max_results": {
                "type": "integer",
                "description": "Number of results to return (1–8). Optional.",
            },
        },
        "required": ["query"],
    },
    handler=web_search_handler,
    timeout_seconds=25.0,
)
