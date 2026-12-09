import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from console.server import ConsoleServer, EmbeddedUvicornServer


@pytest.mark.asyncio
async def test_console_server_stop_does_not_wait_forever_on_open_connection():
    server = ConsoleServer(FastAPI(), "127.0.0.1", 9)
    blocker = asyncio.Event()

    async def hang() -> None:
        await blocker.wait()

    fake = SimpleNamespace(should_exit=False, force_exit=False)
    server._server = fake  # type: ignore[assignment]
    server._task = asyncio.create_task(hang())
    await asyncio.wait_for(server.stop(), timeout=3)
    assert fake.should_exit is True
    assert fake.force_exit is True
    assert server._task is None


def test_embedded_uvicorn_does_not_install_signal_handlers():
    server = EmbeddedUvicornServer.__new__(EmbeddedUvicornServer)
    with server.capture_signals():
        pass
