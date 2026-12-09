"""Facade wiring registry, gate, loop, and episode store."""

from __future__ import annotations

import logging
import asyncio
import time
from typing import Any, Callable

from tools.config import ToolsConfig, load_tools_config
from tools.context import DiscordToolContext
from tools.events import emit_tool_session
from tools.gate import ToolPlan, plan_for_message
from tools.loop import run_openrouter_tool_loop
from tools.registry import ToolRegistry, build_default_registry
from tools.runtime import ToolRuntime
from tools.session import ToolEpisodeStore

logger = logging.getLogger(__name__)

EmitFn = Callable[..., dict[str, Any]]


class ToolService:
    def __init__(
        self,
        *,
        config: ToolsConfig | None = None,
        registry: ToolRegistry | None = None,
        store: ToolEpisodeStore | None = None,
        openai_client: Any | None = None,
        get_enabled: Callable[[], bool] | None = None,
        get_max_rounds: Callable[[], int] | None = None,
        get_allow_autonomous: Callable[[], bool] | None = None,
        get_require_trigger: Callable[[], bool] | None = None,
        get_channel_model: Callable[[int], str] | None = None,
        get_channel_system_instruction: Callable[..., str] | None = None,
        clean_model_output: Callable[[str], str] | None = None,
        openrouter_provider: dict[str, Any] | None = None,
        emit: EmitFn | None = None,
        activity_store: Any = None,
        get_timeout: Any = None,
    ) -> None:
        self.config = config or load_tools_config()
        self.registry = registry or build_default_registry()
        self.store = store or ToolEpisodeStore(
            ttl_seconds=self.config.episode_ttl_seconds
        )
        self.runtime = ToolRuntime(
            self.registry, max_result_chars=self.config.max_result_chars
        )
        self.openai_client = openai_client
        self._get_enabled = get_enabled
        self._get_max_rounds = get_max_rounds
        self._get_allow_autonomous = get_allow_autonomous
        self._get_require_trigger = get_require_trigger
        self.get_channel_model = get_channel_model
        self.get_channel_system_instruction = get_channel_system_instruction
        self.clean_model_output = clean_model_output
        self.openrouter_provider = openrouter_provider or {}
        self.emit = emit
        self.activity_store = activity_store
        self._get_timeout=get_timeout

    def is_enabled(self) -> bool:
        if self._get_enabled is not None:
            return bool(self._get_enabled())
        return self.config.enabled

    def max_rounds(self) -> int:
        if self._get_max_rounds is not None:
            return max(1, min(5, int(self._get_max_rounds())))
        return self.config.max_rounds

    def allow_autonomous(self) -> bool:
        if self._get_allow_autonomous is not None:
            return bool(self._get_allow_autonomous())
        return False

    def require_trigger(self) -> bool:
        return False

    def set_episode_ttl(self, seconds: int) -> None:
        self.store.ttl_seconds = max(60, int(seconds))

    def plan_for_message(
        self,
        message: Any,
        *,
        forced_reply: bool,
        autonomous: bool = False,
        cleaned_text: str | None = None,
    ) -> ToolPlan:
        text = cleaned_text
        if text is None:
            text = str(getattr(message, "content", "") or "")
        return plan_for_message(
            enabled=self.is_enabled(),
            text=text,
            forced_reply=forced_reply,
            autonomous=autonomous,
            allow_autonomous=self.allow_autonomous(),
            require_trigger=self.require_trigger(),
            available_tools=self.registry.names(),
        )

    async def generate(self,*args,**kwargs):
        timeout=self._get_timeout() if self._get_timeout else 60.0
        try:
            return await asyncio.wait_for(self._generate(*args,**kwargs),timeout=timeout)
        except TimeoutError:
            if self.emit is not None:
                self.emit('tool_session',message=args[0] if args else None,summary='工具流程逾時',error='tool_flow_timeout')
            return '今次未讀完，遲啲再試'

    async def _generate(
        self,
        message: Any,
        final_payload: str,
        *,
        plan: ToolPlan,
        media_files: list[dict[str, Any]] | None = None,
        user_parts: list[dict[str, Any]] | None = None,
        memory_context: Any = None,
        semantic_hits: Any = (),
    ) -> str:
        channel = getattr(message, "channel", None)
        channel_id = getattr(channel, "id", None)
        guild = getattr(message, "guild", None)
        guild_id = getattr(guild, "id", None)
        if channel_id is None or self.get_channel_model is None:
            return "錯誤：工具層缺少頻道上下文。"

        model = self.get_channel_model(channel_id)
        if self.get_channel_system_instruction is not None:
            system_instruction = self.get_channel_system_instruction(
                channel_id,
                guild,
                memory_context=memory_context,
                semantic_hits=semantic_hits,
            )
        else:
            system_instruction = ""

        started = time.perf_counter()
        result = await run_openrouter_tool_loop(
            openai_client=self.openai_client,
            model=model,
            system_instruction=system_instruction,
            final_payload=final_payload,
            media_files=media_files,
            user_parts=user_parts,
            runtime=self.runtime,
            store=self.store,
            tool_names=plan.tool_names or self.registry.names(),
            max_rounds=self.max_rounds(),
            guild_id=guild_id,
            channel_id=channel_id,
            openrouter_provider=self.openrouter_provider,
            clean_model_output=self.clean_model_output,
            discord_context=DiscordToolContext(
                guild=guild, channel=channel, requester=getattr(message, "author", None),
                message_id=getattr(message, "id", None),
                activity_store=self.activity_store,
            ),
        )
        latency_ms = (time.perf_counter() - started) * 1000
        if self.emit is not None:
            emit_tool_session(
                self.emit,
                message=message,
                plan_reason=plan.reason,
                need=True,
                calls=result.calls,
                latency_ms=latency_ms,
                source="reply",
                limit_reached=result.limit_reached,
            )
        return result.text

    def status_snapshot(self):
        return {"enabled": self.is_enabled(), "tools": self.registry.public_catalog()}
