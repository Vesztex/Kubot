"""Run uvicorn on the Discord bot's asyncio loop."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os

import uvicorn
from fastapi import FastAPI

logger = logging.getLogger(__name__)


class EmbeddedUvicornServer(uvicorn.Server):
    """Uvicorn server that does not steal SIGINT/SIGTERM from discord.py."""

    @contextlib.contextmanager
    def capture_signals(self):  # type: ignore[override]
        yield


class ConsoleServer:
    def __init__(self, app: FastAPI, host: str, port: int) -> None:
        self.app = app
        self.host = host
        self.port = port
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        config = uvicorn.Config(
            self.app,
            host=self.host,
            port=self.port,
            log_level="info",
            lifespan="off",
            access_log=False,
            timeout_graceful_shutdown=1,
            proxy_headers=True,
            forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"),
        )
        self._server = EmbeddedUvicornServer(config)
        self._task = asyncio.create_task(self._server.serve(), name="kubot-console")
        logger.info("KuBot console listening on http://%s:%s", self.host, self.port)

    async def stop(self) -> None:
        server = self._server
        task = self._task
        self._server = None
        self._task = None
        if server is not None:
            server.should_exit = True
            server.force_exit = True
        if task is None or task.done():
            return
        try:
            await asyncio.wait_for(task, timeout=1)
        except (asyncio.TimeoutError, TimeoutError):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        except asyncio.CancelledError:
            pass
