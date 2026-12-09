import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from console.app import ConsoleContext, create_app
from console.events import EventBus
from kubot.config import RuntimeConfig
from kubot.consolidation import MemoryConsolidationService
from memory.writer import MemoryWriter


@pytest.fixture
def context(tmp_path, memory_store):
    config = RuntimeConfig.from_env({}, tmp_path / "config.json")
    return ConsoleContext(config, memory_store, EventBus(),
        MemoryConsolidationService(memory_store, model_call=AsyncMock(return_value='{}')), allowed_guild_ids={1})


def client(context, **kwargs):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(context, password="secret", **kwargs)), base_url="https://testserver")


async def login(http):
    assert (await http.post("/api/login", json={"password": "secret"})).status_code == 200


@pytest.mark.asyncio
async def test_auth_cookie_logout_and_csrf(context):
    async with client(context) as http:
        assert (await http.get("/api/status")).status_code == 401
        result = await http.post("/api/login", json={"password": "secret"})
        cookie = result.headers["set-cookie"].lower()
        assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
        assert (await http.get("/api/status")).status_code == 200
        assert (await http.patch("/api/controls", json={"muted": True}, headers={"Origin": "https://evil.test"})).status_code == 403
        assert (await http.post("/api/logout")).status_code == 200
        assert (await http.get("/api/status")).status_code == 401


@pytest.mark.asyncio
async def test_login_rate_limit_and_expiry(context):
    now = [100.]
    async with client(context, clock=lambda: now[0]) as http:
        for _ in range(5):
            assert (await http.post("/api/login", json={"password": "bad"})).status_code == 401
        assert (await http.post("/api/login", json={"password": "secret"})).status_code == 429
        now[0] += 61
        await login(http)
        now[0] += 86401
        assert (await http.get("/api/status")).status_code == 401


@pytest.mark.asyncio
async def test_controls_and_status(context):
    async with client(context) as http:
        await login(http)
        result = await http.patch("/api/controls", json={"muted": True, "governor": {"channel_rate_limit": 7}})
        assert result.status_code == 200 and context.config.muted
        assert (await http.patch("/api/controls", json={"invalid": 1})).status_code == 400
        assert context.events.recent()[-1]["kind"] == "control"
        assert {"bot", "config", "metrics", "latency", "errors_5m", "channels", "consolidation"} <= (await http.get("/api/status")).json().keys()


@pytest.mark.asyncio
async def test_memory_crud_and_pending_review(context):
    async with client(context) as http:
        await login(http)
        result = await http.post("/api/memory", json={"kind": "meme", "guild_id": 1, "term": "hello", "meaning": "greeting"})
        assert result.status_code == 200, result.text
        item = result.json()[0]
        assert (await http.patch(f"/api/memory/meme/{item}", json={"meaning": "updated"})).status_code == 200
        snapshot = (await http.get("/api/memory")).json()
        assert "updated" in str(snapshot)
        assert (await http.delete(f"/api/memory/meme/{item}")).status_code == 200
        writer = MemoryWriter(context.store)
        for action in ("confirm", "reject"):
            pending = writer.create_pending(guild_id=1, memory_type="meme", payload={"term": action, "meaning": "test"})
            result = await http.post(f"/api/memory/pending/{pending.id}/{action}")
            assert result.status_code == 200, result.text
            assert writer.get_pending(pending.id).status == ("promoted" if action == "confirm" else "rejected")
        assert (await http.post("/api/memory", json={"kind": "meme", "guild_id": 999, "term": "bad", "meaning": "bad"})).status_code in {400, 403}


@pytest.mark.asyncio
async def test_episode_and_consolidation_routes(context):
    context.store.record_message(guild_id=1, channel_id=10, message_id=1, author_id=2, content="hello")
    context.consolidation.model_call.return_value = '{"summary":"hello","topics":["test"]}'
    async with client(context) as http:
        await login(http)
        assert (await http.post("/api/episodes/run", json={"guild_id": 1})).status_code == 200
        episode = (await http.get("/api/episodes")).json()[0]
        assert (await http.delete(f"/api/episodes/{episode['id']}")).status_code == 200
        assert (await http.delete(f"/api/episodes/{episode['id']}")).status_code == 404
        assert (await http.post("/api/memory/consolidate", json={"guild_id": 1})).status_code == 200


@pytest.mark.asyncio
async def test_sse_framing_and_cleanup(context):
    context.events.emit("control", muted=True)
    async def close_stream():
        await asyncio.sleep(0.03)
        context.events.close()
    async with client(context) as http:
        await login(http)
        task = asyncio.create_task(close_stream())
        response = await http.get("/api/events")
        await task
        assert response.status_code == 200 and "text/event-stream" in response.headers["content-type"]
        assert 'data: {' in response.text and '"kind": "control"' in response.text
        assert response.text.endswith("\n\n")


@pytest.mark.asyncio
async def test_spa_routes(context, tmp_path):
    static = tmp_path / "dist"
    static.mkdir()
    (static / "index.html").write_text("<html>KuBot</html>")
    async with client(context, static_dir=static) as http:
        assert (await http.get("/")).status_code == 303
        assert (await http.get("/login")).status_code == 200
        await login(http)
        for route in ("/", "/memory", "/settings"):
            assert (await http.get(route)).status_code == 200
