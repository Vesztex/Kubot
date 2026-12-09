"""Discord adapter for the minimal core; dependencies are injectable for tests."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time

import aiohttp
import discord
from dotenv import load_dotenv

from console.events import EventBus
from evaluator import (
    ChannelMessageBuffer as RollingBuffer, ChannelReplyCoordinator as ReplyJob,
    ClarifyCooldown, DebounceScheduler, Evaluator, TypingTracker,
    apply_talkativeness_gate, extract_clarify_terms_from_reason, fallback_clarify_key,
)
from evaluator.direct_limit import DirectReplyLimiter as DirectLimit
from kubot.config import RuntimeConfig
from kubot.consolidation import MemoryConsolidationService
from kubot.discord_content import (
    build_message_parts, build_interleaved_openai_user_parts,
    normalize_custom_emojis_for_prompt, prepare_outgoing_guild_content,
    escape_xml_attribute, escape_xml_text, resolve_outgoing_reaction,
)
from kubot.document_extract import extract_text_bytes, is_extractable_attachment, MAX_ATTACHMENTS_PER_MESSAGE
from kubot.document_working_set import DocumentWorkingSet, format_recent_documents_block
from kubot.link_unfurl import extract_http_urls, unfurl_url, MAX_URLS_PER_MESSAGE
from kubot.llm import LLMClient
from kubot.markdown_utils import split_markdown_message
from kubot.social_metrics import SocialMetrics
from kubot.utils import parse_bool, parse_id_set
from memory.retrieval import MemoryRetriever
from memory.index_queue import IndexQueue
from memory.semantic import SemanticRetriever
from memory.prompt import deduplicate_semantic_hits, memory_keys_in_prompt
from memory.store import MemoryStore
from memory.writer import MemoryWriter
from persona.governor import RateGovernor
from persona.instructions import format_memories
from tools.context import DiscordToolContext
from tools.loop import run_tool_loop
from tools.registry import build_default_registry
from tools.runtime import ToolRuntime

log = logging.getLogger(__name__)


class KuBot(discord.Client):
    def __init__(self, *, env=None, config=None, store=None, llm=None, **kwargs):
        self.env = os.environ if env is None else env
        intents = discord.Intents.default()
        intents.message_content = True
        intents.typing = True
        super().__init__(intents=kwargs.pop("intents", intents), **kwargs)
        self.config = config or RuntimeConfig.from_env(self.env)
        self.allowed_guild_ids = parse_id_set(self.env.get("ALLOWED_GUILD_IDS"))
        self.allowed_user_ids = parse_id_set(self.env.get("ALLOWED_USER_IDS"))
        self.store = store or MemoryStore(self.env.get("MEMORY_DB_PATH", "memory.sqlite3"))
        self.writer = MemoryWriter(self.store)
        self.retriever = MemoryRetriever(self.store)
        self.llm = llm or LLMClient(self.env)
        self.index_queue = IndexQueue(lambda: False)
        self.semantic = SemanticRetriever(self.store, self._embed_text, model_id=self.config.embedding_model, embed_batch=self._embed_batch)
        self.semantic.index_queue = self.index_queue
        self.events = EventBus()
        self.metrics = SocialMetrics()
        self.documents = DocumentWorkingSet()
        self.buffer = RollingBuffer(max_messages=self.config.history_max_messages, max_age_seconds=self.config.history_max_age_minutes * 60)
        self.typing_tracker = TypingTracker()
        self.direct_limit = DirectLimit()
        self.clarify_cooldown = ClarifyCooldown()
        self.reply_jobs = ReplyJob(bot_user=lambda: self.user)
        self.governor = RateGovernor(self.config.governor_config())
        self.evaluator = Evaluator(self._evaluate_model)
        self.scheduler = DebounceScheduler(self.buffer, self._evaluate_channel,
            delay_seconds=self.config.evaluator_debounce_seconds,
            max_wait_seconds=self.config.evaluator_max_wait_seconds,
            hold_while=self._typing_active, delay_for=self._evaluation_delay)
        self.consolidation = MemoryConsolidationService(self.store, self.writer, model_call=self._consolidation_model)
        self.tools = ToolRuntime(build_default_registry(), config=self.config)
        self._session = None
        self._background = None
        self._console = None
        self._evaluated = {}
        self._pending_direct = {}
        self._closed_core = False

    def authorized(self, *, user_id, guild_id):
        return user_id in self.allowed_user_ids and (guild_id is None or guild_id in self.allowed_guild_ids)

    def reconfigure(self):
        self.buffer.reconfigure(max_messages=self.config.history_max_messages, max_age_seconds=self.config.history_max_age_minutes * 60)
        self.scheduler.delay_seconds = self.config.evaluator_debounce_seconds
        self.scheduler.max_wait_seconds = self.config.evaluator_max_wait_seconds
        self.governor.config = self.config.governor_config()

    async def setup_hook(self):
        self._session = aiohttp.ClientSession()
        if parse_bool(self.env.get("CONSOLE_ENABLED")):
            from console.app import ConsoleContext, create_app
            from console.server import ConsoleServer
            if not self.env.get("CONSOLE_PASSWORD"):
                raise ValueError("CONSOLE_PASSWORD is required")
            context = ConsoleContext(self.config, self.store, self.events, self.consolidation, self, self.allowed_guild_ids)
            app = create_app(context, password=self.env["CONSOLE_PASSWORD"])
            self._console = ConsoleServer(app, self.env.get("CONSOLE_HOST", "127.0.0.1"), int(self.env.get("PORT", self.env.get("CONSOLE_PORT", "8080"))))
            await self._console.start()
        self._background = asyncio.create_task(self._consolidation_loop(), name="memory-consolidation")

    async def _consolidation_loop(self):
        while True:
            for guild_id in sorted(self.allowed_guild_ids):
                try:
                    await self.consolidation.run_episodes_for_guild(guild_id)
                    result = await self.consolidation.run_guild(guild_id)
                    self.events.emit("consolidation", guild_id=str(guild_id), result=result)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("Memory consolidation failed")
                    self.events.emit("error", stage="consolidation")
            self.store.prune_old_messages()
            await asyncio.sleep(900)

    async def _consolidation_model(self, instruction, prompt):
        response = await self.llm.complete(model=self.config.consolidation_model,
            messages=[{"role": "system", "content": instruction}, {"role": "user", "content": prompt}],
            response_format={"type": "json_object"}, max_tokens=3000)
        return response.choices[0].message.content

    async def _embed_text(self, text):
        return (await self.llm.embed([text], model=self.config.embedding_model))[0]

    async def _embed_batch(self, texts):
        return await self.llm.embed(texts, model=self.config.embedding_model)

    async def _evaluate_model(self, request):
        response = await self.llm.complete(model=self.config.evaluator_model,
            messages=[{"role": "system", "content": self.config.evaluator_system_instruction()},
                      {"role": "user", "content": request}], response_format={"type": "json_object"}, max_tokens=500)
        return response.choices[0].message.content

    def _typing_active(self, channel_id):
        return self.typing_tracker.any_active(channel_id, [row.author_id for row in self.buffer.snapshot(channel_id)])

    def _evaluation_delay(self, channel_id):
        elapsed = self.governor.seconds_since_channel_reply(channel_id)
        return self.config.evaluator_engaged_debounce_seconds if elapsed is not None and elapsed < 120 else self.config.evaluator_debounce_seconds

    async def on_typing(self, channel, user, when):
        gid = getattr(getattr(channel, "guild", None), "id", None)
        if self.authorized(user_id=user.id, guild_id=gid) and not user.bot:
            self.typing_tracker.note(channel.id, user.id)
            self.scheduler.extend_if_pending(channel.id)

    def _direct(self, message):
        if message.guild is None:
            return True
        bot_id = getattr(self.user, "id", None)
        if bot_id is not None and any(user.id == bot_id for user in message.mentions):
            return True
        resolved = getattr(getattr(message, "reference", None), "resolved", None)
        return bot_id is not None and getattr(getattr(resolved, "author", None), "id", None) == bot_id

    async def on_message(self, message):
        guild_id = getattr(message.guild, "id", None)
        if not self.authorized(user_id=message.author.id, guild_id=guild_id):
            return
        if message.author.id == getattr(self.user, "id", None):
            return
        if message.author.bot and not self.config.reply_to_other_bots:
            return
        inserted = self.store.record_message(guild_id=guild_id or 0, channel_id=message.channel.id,
            channel_name=getattr(message.channel, "name", "DM"), message_id=message.id,
            author_id=message.author.id, author_name=message.author.display_name, is_bot=message.author.bot,
            content=message.content, created_at=message.created_at)
        if inserted is None:
            return
        self.metrics.increment("message_seen")
        self.typing_tracker.clear(message.channel.id, message.author.id)
        self.buffer.add(message.channel.id, normalize_custom_emojis_for_prompt(message.content),
            author_id=message.author.id, message_id=message.id, metadata=message)
        if self.config.muted:
            self.metrics.increment("dropped_muted")
            return
        await self._collect_documents(message)
        if self._direct(message):
            if self.direct_limit.check_and_record(message, bot_id=getattr(self.user, "id", None)) is not None:
                return
            if message.guild is not None and self.config.evaluate_mentions:
                self._pending_direct.setdefault(message.channel.id, {})[message.author.id] = message
                self.scheduler.schedule(message.channel.id)
            else:
                await self._queue_reply(message, direct=True)
        elif self.config.autonomous_enabled and message.channel.id in self.config.autonomous_channel_ids:
            self.scheduler.schedule(message.channel.id)

    def _history(self, rows):
        lines = []
        for index, row in enumerate(rows):
            message = row.metadata
            reply_id = getattr(getattr(message, "reference", None), "message_id", "") or ""
            name = getattr(getattr(message, "author", None), "display_name", "member")
            lines.append(f'<msg id="{index}" message_id="{escape_xml_attribute(row.message_id)}" author_id="{escape_xml_attribute(row.author_id)}" author="{escape_xml_attribute(name)}" reply_to_message_id="{escape_xml_attribute(reply_id)}">{escape_xml_text(row.content)}</msg>')
        return "<channel_ambient_history>\n" + "\n".join(lines) + "\n</channel_ambient_history>"

    async def _evaluate_channel(self, channel_id, rows):
        if not rows or self.config.muted:
            return
        pending = list(self._pending_direct.pop(channel_id, {}).values())
        if not pending and self.reply_jobs.has_inflight(channel_id):
            return
        newest = rows[-1].metadata
        if newest is None or (not pending and self._evaluated.get(channel_id) == rows[-1].message_id):
            return
        direct = bool(pending) or self._direct(newest)
        if pending:
            newest = pending[-1]
        if not direct and (not self.config.autonomous_enabled or channel_id not in self.config.autonomous_channel_ids):
            return
        decision = await self.evaluator.evaluate(self._history(rows))
        metric = {"reply": "evaluator_reply", "react": "evaluator_react", "silent": "evaluator_silent", "ask_clarify": "evaluator_reply"}[decision.action]
        self.metrics.increment(metric)
        self._evaluated[channel_id] = rows[-1].message_id
        self.events.emit("evaluator_decision", channel_id=str(channel_id), action=decision.action, reason=decision.reason, shadow=self.config.autonomous_shadow_mode and not direct)
        log.info("Evaluator channel=%s action=%s shadow=%s", channel_id, decision.action, self.config.autonomous_shadow_mode and not direct)
        if self.config.muted or (self.config.autonomous_shadow_mode and not direct):
            return
        action = apply_talkativeness_gate(decision.action, decision.confidence, talkativeness=self.config.evaluator_talkativeness)
        if direct:
            action = "reply"
        if action == "ask_clarify":
            terms = extract_clarify_terms_from_reason(decision.reason) or (fallback_clarify_key(decision.reason),)
            gid = getattr(newest.guild, "id", 0)
            if self.clarify_cooldown.any_cooling(gid, terms):
                return
            self.clarify_cooldown.mark_many(gid, terms)
        if action in {"reply", "ask_clarify"}:
            for target in pending or [newest]:
                await self._queue_reply(target, direct=direct)
        elif action == "react" and self.governor.acquire_react(channel_id).allowed:
            try:
                index = int(decision.target_id) if decision.target_id else len(rows) - 1
                target = rows[index].metadata if 0 <= index < len(rows) else newest
                await target.add_reaction(resolve_outgoing_reaction(decision.emoji, newest.guild))
            except Exception:
                self.governor.release_last_react(channel_id)
                self.events.emit("error", stage="reaction")

    async def _queue_reply(self, message, *, direct):
        async def run():
            if not self._can_send(message, direct=direct):
                return
            if not direct and not self.governor.acquire(message.channel.id).allowed:
                return
            try:
                await self._reply(message, direct=direct)
                if direct:
                    self.governor.record_reply(message.channel.id)
            except Exception:
                if not direct:
                    self.governor.release_last_reply(message.channel.id)
                self.events.emit("error", stage="reply")
                raise
        await self.reply_jobs.submit(message.channel.id, message, run, force=direct)

    def _can_send(self, message, *, direct):
        return not self.config.muted and self.authorized(user_id=message.author.id, guild_id=getattr(message.guild, "id", None)) and (
            direct or (self.config.autonomous_enabled and not self.config.autonomous_shadow_mode and message.channel.id in self.config.autonomous_channel_ids))

    async def _reply(self, message, *, direct):
        if self._session is None:
            self._session = aiohttp.ClientSession()
        current_docs = await self._collect_documents(message)
        reference = getattr(getattr(message, "reference", None), "resolved", None)
        reply_to_bot = getattr(getattr(reference, "author", None), "id", None) == getattr(self.user, "id", None)
        selected = self.documents.select_for_turn(message.channel.id, current_author_id=message.author.id,
            current_text=message.content, current_message_id=message.id, current_docs=current_docs,
            reply_message_id=getattr(getattr(message, "reference", None), "message_id", None), forced_reply=direct,
            reply_to_bot=reply_to_bot, bot_message_id=getattr(reference, "id", None))
        await self._generate_reply(message, direct=direct, selected=selected)

    async def _collect_documents(self, message):
        current_docs = []
        for attachment in message.attachments[:MAX_ATTACHMENTS_PER_MESSAGE]:
            if is_extractable_attachment(filename=attachment.filename, content_type=attachment.content_type):
                if attachment.size > 8 * 1024 * 1024:
                    continue
                doc = self.documents.get(message.channel.id, source_message_id=message.id, filename=attachment.filename)
                if doc is None:
                    try:
                        raw = await asyncio.wait_for(attachment.read(), timeout=12)
                    except (discord.HTTPException, TimeoutError):
                        self.events.emit("error", stage="document_download")
                        continue
                    doc = await asyncio.to_thread(extract_text_bytes, raw, filename=attachment.filename,
                        source_message_id=message.id, author_id=message.author.id, author_name=message.author.display_name)
                current_docs.append(doc)
                self.documents.remember(message.channel.id, doc)
        for url in extract_http_urls(message.content)[:MAX_URLS_PER_MESSAGE]:
            doc = self.documents.get_by_source_url(message.channel.id, source_message_id=message.id, source_url=url)
            if doc is None:
                if self._session is None:
                    self._session = aiohttp.ClientSession()
                doc = await unfurl_url(self._session, url, source_message_id=message.id, author_id=message.author.id, author_name=message.author.display_name)
            current_docs.append(doc)
            self.documents.remember(message.channel.id, doc)
        return current_docs

    async def _generate_reply(self, message, *, direct, selected):
        message_parts = await build_message_parts(message, session=self._session,
            normalize_text=lambda item: normalize_custom_emojis_for_prompt(item.content))
        text, media = message_parts.text, message_parts.media
        for index, item in enumerate(media, 1):
            item.update(ref=str(index), source="current", author=message.author.display_name, author_id=str(message.author.id), discord_message_id=str(message.id))
        reference = getattr(getattr(message, "reference", None), "resolved", None)
        reply_text, reply_media = "", []
        if reference is not None and getattr(reference, "author", None) is not None:
            reply_parts = await build_message_parts(reference, session=self._session,
                normalize_text=lambda item: normalize_custom_emojis_for_prompt(item.content))
            reply_text, reply_media = reply_parts.text, reply_parts.media
            for index, item in enumerate(reply_media, len(media) + 1):
                item.update(ref=str(index), source="reply", author=reference.author.display_name,
                    author_id=str(reference.author.id), discord_message_id=str(reference.id))
        parts = build_interleaved_openai_user_parts(
            history_items=[(self._history(self.buffer.snapshot(message.channel.id)), [])],
            documents_block=format_recent_documents_block(selected), reply_block=reply_text, reply_media=reply_media,
            user_turn_block=text, current_media=media,
            current_speaker=message.author.display_name, current_speaker_id=str(message.author.id))
        memories = self.retriever.retrieve(guild_id=getattr(message.guild, "id", 0), current_user_id=message.author.id,
            mentioned_user_ids=[member.id for member in message.mentions])
        included = memory_keys_in_prompt(memories)
        hits = await self.semantic.retrieve(guild_id=getattr(message.guild, "id", 0), query=message.content,
            model_id=self.config.embedding_model, exclude_keys=included)
        hits = deduplicate_semantic_hits(hits, exclude_keys=included)
        episodes = self.consolidation.list_recent_episodes(getattr(message.guild, "id", 0), message.channel.id, limit=10)
        memory_data = format_memories(memories) + "\n<retrieved_memory_data>" + escape_xml_text(json.dumps({
            "episodes": [{"summary": row["summary"], "ended_at": row["ended_at"]} for row in episodes],
            "semantic": [{"kind": row.memory_type, "text": row.text} for row in hits]}, ensure_ascii=False)) + "</retrieved_memory_data>"
        messages = [{"role": "system", "content": self.config.resolved_persona_instruction() + "\n" + memory_data}, {"role": "user", "content": parts}]
        started = time.monotonic()
        self.metrics.increment("llm_calls")
        if self.config.tools_enabled and (direct or self.config.tools_allow_autonomous):
            context = DiscordToolContext(message.guild, message.channel, message.author, message.id)
            output = await run_tool_loop(self.llm, model=self.config.main_model, messages=messages, runtime=self.tools, discord_context=context)
        else:
            response = await self.llm.complete(model=self.config.main_model, messages=messages)
            output = response.choices[0].message.content or ""
        self.metrics.record_latency_ms((time.monotonic() - started) * 1000)
        if not self._can_send(message, direct=direct):
            return
        output, sticker_ids = prepare_outgoing_guild_content(output, message.guild)
        chunks = list(split_markdown_message(output)) or ([""] if sticker_ids else [])
        for index, chunk in enumerate(chunks):
            options = {"allowed_mentions": discord.AllowedMentions.none()}
            if index == 0 and sticker_ids:
                options["stickers"] = sticker_ids
            sent = await message.reply(chunk or None, mention_author=False, **options) if direct else await message.channel.send(chunk or None, **options)
            self.reply_jobs.mark_delivered(message.channel.id, message)
            self.documents.mark_used_in_bot_reply(message.channel.id, sent.id, selected)
            self.store.record_message(guild_id=getattr(message.guild, "id", 0), channel_id=message.channel.id,
                channel_name=getattr(message.channel, "name", "DM"), message_id=sent.id,
                author_id=self.user.id, author_name=getattr(self.user, "display_name", "KuBot"), is_bot=True, content=chunk)
            self.buffer.add(message.channel.id, chunk, author_id=self.user.id, message_id=sent.id, metadata=sent)
            self.metrics.increment("reply_sent")
        self.events.emit("reply", channel_id=str(message.channel.id), direct=direct)

    async def close(self):
        if not self._closed_core:
            self._closed_core = True
            await self.scheduler.close()
            await self.reply_jobs.close()
            await self.index_queue.close()
            if self._background:
                self._background.cancel()
                await asyncio.gather(self._background, return_exceptions=True)
            if self._console:
                await self._console.stop()
            if self._session:
                await self._session.close()
            await self.llm.close()
            self.events.close()
        await super().close()

    @classmethod
    def run_from_env(cls):
        load_dotenv()
        from preflight import validate_environment
        failures = [check for check in validate_environment() if not check.ok]
        if failures:
            raise ValueError("; ".join(check.message for check in failures))
        logging.basicConfig(level=logging.INFO)
        cls().run(os.environ["DISCORD_BOT_TOKEN"])
