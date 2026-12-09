"""Async OpenAI-compatible and native Gemini model transport."""
from __future__ import annotations

import asyncio
import json
import os

import httpx
from openai import AsyncOpenAI

from kubot.gemini import GeminiClient
from kubot.utils import parse_json


class LLMClient:
    def __init__(self, env=None, *, openai_client=None, gemini_client=None):
        self.env = os.environ if env is None else env
        self._openai = openai_client
        self._gemini = gemini_client
        self._http = None

    def _client(self, model):
        native = model.startswith("gemini::") or model == "gemini-embedding-001"
        if native:
            if self._gemini is None:
                self._http = httpx.AsyncClient(timeout=60)
                self._gemini = GeminiClient(self._http, self.env.get("GEMINI_API_KEY", ""), environ=self.env)
            name = model.removeprefix("gemini::")
            if name == "gemini-embedding-001":
                name = self.env.get("GEMINI_API_MODE", "cloud") + "/" + name
            return self._gemini, name
        if self._openai is None:
            backend = self.env.get("MODEL_BACKEND", "openrouter")
            use_router = backend == "openrouter" and bool(self.env.get("OPENROUTER_API_KEY"))
            key = self.env.get("OPENROUTER_API_KEY") if use_router else self.env.get("OPENAI_API_KEY")
            url = self.env.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1") if use_router else self.env.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
            self._openai = AsyncOpenAI(api_key=key, base_url=url, max_retries=0)
        return self._openai, model

    async def _retry(self, call):
        for attempt in range(3):
            try:
                return await call()
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                if status is None:
                    status = getattr(getattr(exc, "response", None), "status_code", None)
                if status not in {429, 503} or attempt == 2:
                    raise
                await asyncio.sleep((1.5, 3.0)[attempt])

    async def complete(self, *, model, messages, temperature=0.7, max_tokens=1500, response_format=None, tools=None):
        client, name = self._client(model)
        kwargs = dict(model=name, messages=messages, temperature=temperature, max_tokens=max_tokens)
        if response_format is not None:
            kwargs["response_format"] = response_format
        if tools:
            kwargs["tools"] = tools
        call = client.complete if isinstance(client, GeminiClient) or client is self._gemini else client.chat.completions.create
        response = await self._retry(lambda: call(**kwargs))
        message = response.choices[0].message
        if response_format == {"type": "json_object"} and message.content:
            message.content = json.dumps(parse_json(message.content), ensure_ascii=False)
        return response

    async def embed(self, texts, *, model=None):
        if not texts:
            return []
        model = model or self.env.get("EMBEDDING_MODEL") or ("gemini-embedding-001" if self.env.get("MODEL_BACKEND") == "gemini" else "openai/text-embedding-3-small")
        client, name = self._client(model)
        call = client.embed if client is self._gemini else client.embeddings.create
        if client is self._gemini:
            vectors = []
            for text in texts:
                response = await self._retry(lambda: call(model=name, input=text))
                vectors.append(response.data[0].embedding)
            return vectors
        response = await self._retry(lambda: call(model=name, input=list(texts)))
        return [row.embedding for row in sorted(response.data, key=lambda row: row.index)]

    async def close(self):
        if self._openai is not None:
            await self._openai.close()
        if self._http is not None:
            await self._http.aclose()
