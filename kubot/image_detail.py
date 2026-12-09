"""Negotiate the highest accepted image detail without changing chat models."""

from __future__ import annotations

import logging
import re
import time
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable
from typing import Any

logger = logging.getLogger(__name__)
_CACHE_TTL = 3600
IMAGE_DETAIL_POLICIES = frozenset({"auto", "original", "high", "low", "default"})
_accepted: OrderedDict[tuple[str, int, str, str], tuple[float, int]] = OrderedDict()
_observer: ContextVar[Callable[..., Any] | None] = ContextVar("image_detail_observer", default=None)
_policy: ContextVar[str] = ContextVar("image_detail_policy", default="auto")


@contextmanager
def image_detail_events(observer: Callable[..., Any], *, policy: str = "auto"):
    """Bind diagnostics to this request, isolated from concurrent channels."""
    token = _observer.set(observer)
    policy_token = _policy.set(policy)
    try:
        yield
    finally:
        _observer.reset(token)
        _policy.reset(policy_token)


def _report(key, level, status, attempts, cache_hit, image_count):
    observer = _observer.get()
    if observer is None:
        return
    try:
        observer(
            backend=key[0], model=key[2], detail=level or "default",
            status=status, attempted_levels=list(attempts), cache_hit=cache_hit,
            image_count=image_count,
            requested_detail=key[3],
        )
    except Exception:
        # Console failures must not fail or repeat a successful model request.
        logger.exception("Could not report image detail to console")


def _cache_hit(key):
    cached = _accepted.get(key)
    return bool(cached and time.monotonic() - cached[0] < _CACHE_TTL)


def _start(key: tuple[str, int, str, str]) -> int:
    cached = _accepted.get(key)
    return cached[1] if cached and time.monotonic() - cached[0] < _CACHE_TTL else 0


def _remember(key: tuple[str, int, str, str], index: int) -> None:
    _accepted[key] = (time.monotonic(), index)
    _accepted.move_to_end(key)
    while len(_accepted) > 128:
        _accepted.popitem(last=False)


def _resolution_rejected(exc: Exception, *, gemini: bool = False) -> bool:
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status not in (400, 422):
        return False
    text = str(exc).lower()
    fields = ("media_resolution", "mediaresolution", "media resolution") if gemini else (
        "image_url.detail", "image detail", "'detail'", '"detail"', "detail must",
        "detail value", "detail level", "detail:", "detail=", "detail is", "detail parameter",
    )
    return any(field in text for field in fields) and any(
        word in text for word in (
            "invalid", "unsupported", "not supported", "not permitted", "not allowed",
            "unknown", "unrecognized", "must be", "must have", "expected", "allowed values",
            "extra inputs", "only supported",
        )
    )


def _image_messages(messages: list[dict[str, Any]], detail: str | None) -> tuple[list[dict[str, Any]], bool]:
    result = []
    found = False
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url" and isinstance(part.get("image_url"), dict):
                    found = True
                    image = dict(part["image_url"])
                    image.pop("detail", None)
                    if detail is not None:
                        image["detail"] = detail
                    part = {**part, "image_url": image}
                parts.append(part)
            message = {**message, "content": parts}
        result.append(message)
    return result, found


async def create_with_image_detail(client: Any, *, image_policy: str | None = None, **kwargs: Any) -> Any:
    """Probe original -> high -> low -> provider default; cache successes for 1h.

    Only explicit detail validation errors trigger retries. Rate limits, auth,
    size limits and other errors remain the caller's responsibility.
    """
    messages = kwargs.get("messages", [])
    _, has_images = _image_messages(messages, None)
    if not has_images:
        return await client.chat.completions.create(**kwargs)
    policy = image_policy or _policy.get()
    if policy not in IMAGE_DETAIL_POLICIES:
        raise ValueError("Invalid image detail policy")
    key = ("openrouter", id(client), kwargs["model"], policy)
    levels = ("original", "high", "low", None)
    if policy != "auto":
        levels = levels[levels.index(None if policy == "default" else policy):]
    attempts = []
    cache_hit = _cache_hit(key)
    image_count = sum(
        isinstance(part, dict) and part.get("type") == "image_url"
        for msg in messages if isinstance(msg.get("content"), list)
        for part in msg["content"]
    )
    for index in range(_start(key), len(levels)):
        attempts.append(levels[index] or "default")
        routed, _ = _image_messages(messages, levels[index])
        try:
            response = await client.chat.completions.create(**{**kwargs, "messages": routed})
        except Exception as exc:
            if index == len(levels) - 1 or not _resolution_rejected(exc):
                _report(key, levels[index], "failed", attempts, cache_hit, image_count)
                raise
            _report(key, levels[index], "rejected", attempts, cache_hit, image_count)
            logger.info("Image detail %s rejected by %s; trying next level", levels[index], kwargs["model"])
            continue
        _remember(key, index)
        _report(key, levels[index], "accepted", attempts, cache_hit, image_count)
        return response
