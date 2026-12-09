from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import httpx
import pytest
from kubot.llm import LLMClient
from kubot.gemini import GeminiClient, chat_payload


def response(content="hello"):
    return NS(choices=[NS(message=NS(content=content, tool_calls=[]))])


@pytest.mark.asyncio
async def test_json_repair_retry_and_embedding_order(monkeypatch):
    error = httpx.HTTPStatusError("retry", request=httpx.Request("POST", "https://example.com"), response=httpx.Response(429))
    create = AsyncMock(side_effect=[error, response(r'{"path":"C:\unknown"}')])
    client = NS(chat=NS(completions=NS(create=create)), embeddings=NS(create=AsyncMock(return_value=NS(data=[NS(index=1, embedding=[2.]), NS(index=0, embedding=[1.])]))))
    sleep = AsyncMock()
    monkeypatch.setattr("kubot.llm.asyncio.sleep", sleep)
    llm = LLMClient({}, openai_client=client)
    result = await llm.complete(model="test", messages=[], response_format={"type": "json_object"})
    import json
    assert json.loads(result.choices[0].message.content)["path"] == r"C:\unknown"
    sleep.assert_awaited_once_with(1.5)
    assert await llm.embed(["a", "b"]) == [[1.], [2.]]
    assert await llm.embed([]) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("status, attempts", [(503, 3), (429, 3), (401, 1)])
async def test_retry_boundaries(monkeypatch, status, attempts):
    error = NS(status_code=status)
    class Failure(Exception):
        status_code = error.status_code
    create = AsyncMock(side_effect=Failure())
    monkeypatch.setattr("kubot.llm.asyncio.sleep", AsyncMock())
    llm = LLMClient({}, openai_client=NS(chat=NS(completions=NS(create=create))))
    with pytest.raises(Failure):
        await llm.complete(model="test", messages=[])
    assert create.await_count == attempts


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["cloud", "developer"])
async def test_native_gemini_chat_and_batch_embeddings(mode):
    requests = []
    def handle(request):
        requests.append(request)
        if request.url.path.endswith("generateContent"):
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "hello"}]}}]})
        if mode == "cloud":
            return httpx.Response(200, json={"predictions": [{"embeddings": {"values": [0.2, 0.8], "statistics": {"token_count": 2}}}]})
        return httpx.Response(200, json={"embedding": {"values": [0.2, 0.8]}})
    env = {"GEMINI_API_MODE": mode, "GOOGLE_CLOUD_PROJECT": "test-project", "MODEL_BACKEND": "gemini"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        llm = LLMClient(env, gemini_client=GeminiClient(http, "test-key", environ=env))
        result = await llm.complete(model=f"gemini::{mode}/gemini-3.8-flash", messages=[{"role": "user", "content": "hello"}])
        assert result.choices[0].message.content == "hello"
        assert await llm.embed(["a", "b"]) == [[0.2, 0.8], [0.2, 0.8]]
    assert len(requests) == 3
    assert all(request.headers["x-goog-api-key"] == "test-key" for request in requests)
    assert all("test-key" not in str(request.url) for request in requests)


def test_openai_backend_selection(monkeypatch):
    factory = __import__('unittest.mock', fromlist=['Mock']).Mock()
    monkeypatch.setattr("kubot.llm.AsyncOpenAI", factory)
    llm = LLMClient({"MODEL_BACKEND": "openai", "OPENAI_API_KEY": "key", "OPENAI_BASE_URL": "https://example.com/v1"})
    llm._client("test")
    factory.assert_called_once_with(api_key="key", base_url="https://example.com/v1", max_retries=0)


def test_gemini_preserves_tool_schema():
    payload = chat_payload({"model": "cloud/gemini-3.8-flash", "messages": [{"role": "system", "content": "system"}, {"role": "user", "content": "hello"}],
        "tools": [{"type": "function", "function": {"name": "find_member", "description": "lookup", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}}]})
    assert payload["tools"][0]["functionDeclarations"][0]["name"] == "find_member"
