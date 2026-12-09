"""Console event helpers for the tools layer."""

from __future__ import annotations

from typing import Any, Callable


EmitFn = Callable[..., dict[str, Any]]


def emit_tool_session(
    emit: EmitFn,
    *,
    message: Any | None = None,
    plan_reason: str,
    need: bool,
    calls: list[dict[str, Any]] | None = None,
    latency_ms: float | None = None,
    source: str = "reply",
    summary: str | None = None,
    limit_reached: bool = False,
) -> dict[str, Any]:
    call_list = calls or []
    if summary is None:
        if not need:
            summary = f"tools skipped: {plan_reason}"
        elif not call_list:
            summary = f"tools planned ({plan_reason}), no calls"
        else:
            names = ", ".join(item.get("tool", "?") for item in call_list)
            summary = f"tools: {names} ({len(call_list)})"
    payload: dict[str, Any] = {
        "kind_hint": "tool_session",
        "need": need,
        "plan_reason": plan_reason,
        "calls": call_list,
        "call_count": len(call_list),
        "source": source,
        "summary": summary,
        "limit_reached": limit_reached,
    }
    if latency_ms is not None:
        payload["latency_ms"] = round(latency_ms, 1)
    return emit("tool_session", message=message, **payload)
