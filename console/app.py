"""Password-authenticated minimal console with a single runtime context."""
from __future__ import annotations

import inspect
import json
import math
import os
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from console.events import EventBus, jsonable_event
from console.memory import forget_operator_memory, memory_snapshot, resolve_pending, upsert_operator_memory
from kubot.config import RuntimeConfig
from memory.store import MemoryStore
from memory.writer import MemoryWriter


@dataclass
class ConsoleContext:
    config: RuntimeConfig
    store: MemoryStore
    events: EventBus
    consolidation: object = None
    bot: object = None
    allowed_guild_ids: set | None = None


def create_app(context: ConsoleContext, *, password=None, static_dir=None, clock=time.monotonic):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    password = os.environ.get("CONSOLE_PASSWORD", "") if password is None else password
    sessions = {}
    attempts = defaultdict(deque)
    writer = MemoryWriter(context.store)
    static = Path(static_dir) if static_dir else Path(__file__).parent / "web" / "dist"

    def authenticated(request):
        token = request.cookies.get("kubot_session", "")
        if sessions.get(token, 0) <= clock():
            sessions.pop(token, None)
            return False
        return True

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.url.path.startswith("/api/") and request.url.path != "/api/login" and not authenticated(request):
            return JSONResponse({"detail": "authentication required"}, status_code=401)
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("origin"):
            origin = urlsplit(request.headers["origin"])
            if origin.netloc != request.url.netloc or origin.scheme != request.url.scheme:
                return JSONResponse({"detail": "cross-origin request denied"}, status_code=403)
        response = await call_next(request)
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY"})
        return response

    async def body(request):
        if len(await request.body()) > 65536:
            raise HTTPException(413, "request too large")
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, "invalid JSON")
        if not isinstance(data, dict):
            raise HTTPException(400, "expected an object")
        return data

    async def invoke(function, *args, **kwargs):
        try:
            result = function(*args, **kwargs)
            if inspect.isawaitable(result):
                result = await result
            return jsonable_encoder(result)
        except (ValueError, TypeError, KeyError) as exc:
            raise HTTPException(400, str(exc))
        except PermissionError as exc:
            raise HTTPException(403, str(exc))

    def guild_id(data):
        allowed = context.allowed_guild_ids or set()
        value = data.get("guild_id", next(iter(allowed)) if len(allowed) == 1 else None)
        try:
            value = int(value)
        except (TypeError, ValueError):
            raise HTTPException(400, "guild_id required")
        if value not in allowed:
            raise HTTPException(403, "guild not allowed")
        return value

    def consolidation():
        if context.consolidation is None:
            raise HTTPException(503, "consolidation unavailable")
        return context.consolidation

    @app.post("/api/login")
    async def login(request: Request):
        now = clock()
        for token, expiry in list(sessions.items()):
            if expiry <= now:
                del sessions[token]
        for host, queue in list(attempts.items()):
            while queue and now - queue[0] >= 60:
                queue.popleft()
            if not queue:
                del attempts[host]
        queue = attempts[request.client.host if request.client else "unknown"]
        if len(queue) >= 5:
            raise HTTPException(429, "too many login attempts", headers={"Retry-After": "60"})
        queue.append(now)
        supplied = (await body(request)).get("password")
        if not password or not isinstance(supplied, str) or not secrets.compare_digest(supplied.encode(), password.encode()):
            raise HTTPException(401, "invalid password")
        token = secrets.token_urlsafe(32)
        sessions[token] = now + 86400
        response = JSONResponse({"ok": True})
        # Uvicorn applies forwarded scheme only for trusted proxy peers.
        response.set_cookie("kubot_session", token, max_age=86400, httponly=True, secure=request.url.scheme == "https", samesite="strict")
        return response

    @app.post("/api/logout")
    async def logout(request: Request):
        sessions.pop(request.cookies.get("kubot_session"), None)
        response = JSONResponse({"ok": True})
        response.delete_cookie("kubot_session")
        return response

    @app.get("/api/status")
    async def status():
        bot = context.bot
        with context.store.connect() as connection:
            channels = [dict(row) for row in connection.execute("SELECT guild_id, channel_id, MAX(channel_name) AS channel_name, COUNT(*) AS messages FROM channel_messages GROUP BY guild_id, channel_id")]
        latency = getattr(bot, "latency", 0.0)
        return {"bot": {"ready": bool(bot and bot.is_ready()), "user": str(getattr(bot, "user", ""))},
                "config": context.config.to_dict(), "metrics": bot.metrics.snapshot() if bot else {},
                "latency": latency if math.isfinite(latency) else None,
                "errors_5m": context.events.error_count_since(300), "channels": channels,
                "consolidation": {str(gid): context.consolidation.status(gid) for gid in context.allowed_guild_ids or ()} if context.consolidation else {}}

    @app.patch("/api/controls")
    async def controls(request: Request):
        patch = await body(request)
        result = await invoke(context.config.update, patch)
        if context.bot:
            context.bot.reconfigure()
        context.events.emit("control", patch=patch)
        return result

    @app.get("/api/events")
    async def events(request: Request):
        async def stream():
            async for event in context.events.stream(replay=context.events.recent()):
                if await request.is_disconnected():
                    return
                yield "data: " + json.dumps(jsonable_event(event), ensure_ascii=False) + "\n\n"
        return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.get("/api/memory")
    async def memory():
        return memory_snapshot(context.store)

    async def upsert(request, kind=None, item_id=None):
        data = await body(request)
        selected = kind or data.get("kind") or data.get("memory_type")
        result = await invoke(upsert_operator_memory, writer, kind=selected, body=data, record_id=item_id,
                              default_guild_id=next(iter(context.allowed_guild_ids)) if len(context.allowed_guild_ids or ()) == 1 else None,
                              allowed_guild_ids=context.allowed_guild_ids)
        context.events.emit("memory", action="upsert", kind_name=selected)
        return result

    @app.post("/api/memory")
    async def create_memory(request: Request):
        return await upsert(request)

    @app.patch("/api/memory/{kind}/{item_id}")
    async def update_memory(request: Request, kind: str, item_id: int):
        return await upsert(request, kind, item_id)

    @app.delete("/api/memory/{kind}/{item_id}")
    async def delete_memory(kind: str, item_id: int):
        result = await invoke(forget_operator_memory, writer, kind=kind, record_id=item_id)
        context.events.emit("memory", action="delete", item_id=item_id)
        return result

    async def pending(pending_id, action):
        result = await invoke(resolve_pending, writer, pending_id, action)
        context.events.emit("memory", action=action, pending_id=pending_id)
        return result

    @app.post("/api/memory/pending/{pending_id}/confirm")
    async def confirm(pending_id: int):
        return await pending(pending_id, "confirm")

    @app.post("/api/memory/pending/{pending_id}/reject")
    async def reject(pending_id: int):
        return await pending(pending_id, "reject")

    @app.post("/api/memory/consolidate")
    async def consolidate(request: Request):
        result = await invoke(consolidation().run_guild, guild_id(await body(request)), force=True)
        context.events.emit("consolidation", result=result)
        return result

    @app.get("/api/episodes")
    async def episodes():
        return consolidation().list_recent_episodes()

    @app.post("/api/episodes/run")
    async def run_episodes(request: Request):
        result = await invoke(consolidation().run_episodes_for_guild, guild_id(await body(request)), force=True)
        context.events.emit("episodes", result=result)
        return result

    @app.delete("/api/episodes/{episode_id}")
    async def delete_episode(episode_id: int):
        if not consolidation().delete_episode(episode_id):
            raise HTTPException(404, "episode not found")
        context.events.emit("episodes", action="delete", episode_id=episode_id)
        return {"ok": True}

    if (static / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

    @app.get("/")
    @app.get("/memory")
    @app.get("/settings")
    @app.get("/login")
    async def spa(request: Request):
        if request.url.path != "/login" and not authenticated(request):
            return RedirectResponse("/login", status_code=303)
        index = static / "index.html"
        if not index.is_file():
            raise HTTPException(503, "console frontend has not been built")
        return FileResponse(index)

    return app
