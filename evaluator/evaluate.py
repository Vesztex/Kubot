from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal, Mapping, Sequence

from kubot.utils import repair_json_escapes as _repair_json_escapes

Action = Literal["reply", "silent", "ask_clarify", "react"]
Confidence = Literal["high", "low"]
ProviderCallback = Callable[[Any], Awaitable[str | Mapping[str, Any]]]

_ACTIONS = frozenset(("reply", "silent", "ask_clarify", "react"))
_CONFIDENCES = frozenset(("high", "low"))
_FIELDS = frozenset(("action", "confidence", "reason"))
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_RAW_PREVIEW_LIMIT = 500


def _normalize_confidence(value: Any) -> Confidence:
    """Accept high/low, plus numeric scores from OpenRouter flash models."""
    if type(value) is str:
        normalized = value.strip().lower()
        if normalized in _CONFIDENCES:
            return normalized  # type: ignore[return-value]
        raise ValueError("invalid evaluator confidence")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("invalid evaluator confidence")
    score = float(value)
    if score > 1.0:
        score /= 100.0
    if not 0.0 <= score <= 1.0:
        raise ValueError("invalid evaluator confidence")
    return "high" if score >= 0.7 else "low"


def _raw_preview(value: Any, *, limit: int = _RAW_PREVIEW_LIMIT) -> str:
    if isinstance(value, (Mapping, Sequence)) and not isinstance(value, (str, bytes)):
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = str(value)
    text = " ".join(text.split())
    if len(text) > limit:
        return text[:limit] + "…"
    return text


def _loads_with_escape_repair(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return json.loads(_repair_json_escapes(text))


def _load_json_object(value: str | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(value, Mapping):
        parsed: Any = dict(value)
    elif isinstance(value, str):
        text = _FENCE.sub("", value.strip()).strip()
        try:
            parsed = _loads_with_escape_repair(text)
        except (json.JSONDecodeError, TypeError) as exc:
            start = text.find("{")
            end = text.rfind("}")
            if start < 0 or end <= start:
                raise ValueError("evaluator response must be valid JSON") from exc
            try:
                parsed = _loads_with_escape_repair(text[start : end + 1])
            except (json.JSONDecodeError, TypeError) as nested_exc:
                raise ValueError("evaluator response must be valid JSON") from nested_exc
        if isinstance(parsed, str):
            return _load_json_object(parsed)
    else:
        raise ValueError("evaluator response must be a JSON object")

    if isinstance(parsed, list) and len(parsed) == 1 and isinstance(parsed[0], Mapping):
        parsed = dict(parsed[0])
    if not isinstance(parsed, dict):
        raise ValueError("evaluator response must be a JSON object")
    return _unwrap_decision(parsed)


def _unwrap_decision(decoded: dict[str, Any]) -> dict[str, Any]:
    lowered = {str(key).strip().lower(): value for key, value in decoded.items()}
    if "action" in lowered:
        return lowered
    nested = [
        value
        for value in decoded.values()
        if isinstance(value, Mapping)
        and "action" in {str(key).strip().lower() for key in value}
    ]
    if len(nested) == 1:
        return {str(key).strip().lower(): value for key, value in nested[0].items()}
    return lowered


def _normalize_target_id(value: Any) -> str:
    """Local buffer row id. 0 is valid; ignore blank / unrelated types."""
    if type(value) is bool or value is None:
        return ""
    if type(value) is int:
        return str(value) if value >= 0 else ""
    if type(value) is str:
        text = value.strip()
        return text if text else ""
    return ""


@dataclass(frozen=True, slots=True)
class EvaluatorDecision:
    action: Action
    confidence: Confidence
    reason: str
    emoji: str = ""
    target_id: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @classmethod
    def silent(cls, reason: str = "evaluator_error", **diagnostics: Any) -> EvaluatorDecision:
        return cls(action="silent", confidence="low", reason=reason, diagnostics=diagnostics)

    @classmethod
    def parse(cls, value: str | Mapping[str, Any]) -> EvaluatorDecision:
        """Accept an explicit bare silent decision or validate the full schema."""
        decoded = _load_json_object(value)
        action = decoded.get("action")
        if (
            decoded.keys() == {"action"}
            and type(action) is str
            and action.strip().lower() == "silent"
        ):
            return cls.silent("model_silent_without_details")
        missing = _FIELDS - set(decoded)
        if missing:
            raise ValueError("evaluator response must contain action, confidence, reason")
        if type(action) is not str:
            raise ValueError("invalid evaluator action")
        action = action.strip().lower()
        if action not in _ACTIONS:
            raise ValueError("invalid evaluator action")
        confidence = _normalize_confidence(decoded["confidence"])
        reason = decoded["reason"]
        if type(reason) is not str or not reason.strip():
            raise ValueError("evaluator reason must be a non-empty string")
        emoji = ""
        target_id = ""
        if action == "react":
            raw_emoji = decoded.get("emoji")
            if type(raw_emoji) is not str or not raw_emoji.strip():
                raise ValueError("react emoji must be a non-empty string")
            emoji = raw_emoji.strip()
            target_id = _normalize_target_id(decoded.get("target_id"))
        return cls(
            action=action,  # type: ignore[arg-type]
            confidence=confidence,
            reason=reason.strip(),
            emoji=emoji,
            target_id=target_id,
        )


class Evaluator:
    """Provider-neutral evaluator with a fail-closed (silent) policy."""

    def __init__(
        self,
        provider: ProviderCallback,
        *,
        timeout_seconds: float = 10.0,
        logger: logging.Logger | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.provider = provider
        self.timeout_seconds = timeout_seconds
        self.logger = logger or logging.getLogger(__name__)

    async def evaluate(self, request: Any) -> EvaluatorDecision:
        raw: Any = None
        try:
            async with asyncio.timeout(self.timeout_seconds):
                raw = await self.provider(request)
            return EvaluatorDecision.parse(raw)
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            self.logger.warning("Evaluator provider timed out")
            return EvaluatorDecision.silent("evaluator_timeout", error_type="TimeoutError")
        except Exception as exc:
            err_name = type(exc).__name__
            if err_name in {"RateLimitError", "NotFoundError", "APIStatusError"}:
                self.logger.warning("Evaluator provider failed: %s", exc)
            elif raw is not None:
                self.logger.exception(
                    "Evaluator provider or parser failed raw=%s",
                    _raw_preview(raw),
                )
            else:
                self.logger.exception("Evaluator provider or parser failed")
            cause = exc.__cause__
            if raw is not None:
                reason = "evaluator_invalid_json" if isinstance(cause, json.JSONDecodeError) else "evaluator_invalid_decision"
            else:
                reason = "evaluator_provider_error"
            return EvaluatorDecision.silent(
                "evaluator_error", failure_reason=reason, error_type=err_name,
                status=getattr(exc, "status_code", None),
                model=getattr(exc, "kubot_model", None),
                attempted_models=getattr(exc, "kubot_attempted_models", None),
                request_id=getattr(exc, "request_id", None),
                json_position=cause.pos if isinstance(cause, json.JSONDecodeError) else None,
                backend=getattr(exc, "kubot_backend", None),
            )


async def run_evaluator(
    provider: ProviderCallback,
    request: Any,
    *,
    timeout_seconds: float = 10.0,
) -> EvaluatorDecision:
    return await Evaluator(
        provider, timeout_seconds=timeout_seconds
    ).evaluate(request)
