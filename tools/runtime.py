"""Execute registered tools with timeouts and truncation."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from tools.registry import ToolRegistry
from kubot.config import RuntimeConfig

logger = logging.getLogger(__name__)


def truncate_result(payload: Any, max_chars: int) -> str:
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) <= max_chars:
        return text
    return json.dumps(
        {
            "truncated": True,
            "max_chars": max_chars,
            "preview": text[: max_chars - 80] + "…",
        },
        ensure_ascii=False,
    )


class ToolRuntime:
    def __init__(
        self,
        registry: ToolRegistry,
        *,
        max_result_chars: int = 4000,
        config: RuntimeConfig | None = None,
    ) -> None:
        self.registry = registry
        self.max_result_chars = max_result_chars
        self.config = config

    async def execute(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        **context: Any,
    ) -> str:
        result, _media = await self.execute_with_media(name, args, **context)
        return result

    async def execute_with_media(self, name, args=None, **context):
        if self.config is not None and not self.config.tools_enabled:
            return '{"error":"tools_disabled"}', []
        spec = self.registry.get(name)
        if spec is None:
            return truncate_result(
                {"error": "unknown_tool", "name": name},
                self.max_result_chars,
            ), []
        try:
            # Args win over ambient context (e.g. explicit guild_id).
            payload = {**context, **(args or {})}
            # Permission-sensitive tools must never accept model-supplied context.
            payload["_discord_context"] = context.get("_discord_context")
            result = await asyncio.wait_for(
                spec.handler(**payload),
                timeout=spec.timeout_seconds,
            )
        except asyncio.TimeoutError:
            logger.warning("Tool %s timed out after %.1fs", name, spec.timeout_seconds)
            result = {
                "error": "timeout",
                "name": name,
                "timeout_seconds": spec.timeout_seconds,
            }
        except Exception as exc:
            logger.exception("Tool %s failed", name)
            result = {
                "error": "tool_failed",
                "name": name,
                "detail": str(exc),
            }
        media = result.pop("_model_media", []) if isinstance(result, dict) else []
        return truncate_result(result, self.max_result_chars), media

    async def execute_many_with_media(self, calls, **context):
        return list(await asyncio.gather(*(self.execute_with_media(name, args, **context) for name, args in calls)))

    async def execute_many(
        self,
        calls: list[tuple[str, dict[str, Any]]],
        **context: Any,
    ) -> list[str]:
        if not calls:
            return []
        return list(
            await asyncio.gather(
                *(self.execute(name, args, **context) for name, args in calls)
            )
        )
