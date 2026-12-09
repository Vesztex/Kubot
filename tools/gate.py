"""Check execution permissions; the model selects tools by meaning, not phrases."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ToolPlan:
    need: bool
    tool_names: list[str] = field(default_factory=list)
    reuse_ids: list[str] = field(default_factory=list)
    reason: str = "disabled"


def plan_for_message(
    *,
    enabled: bool,
    text: str,
    forced_reply: bool,
    autonomous: bool = False,
    allow_autonomous: bool = False,
    require_trigger: bool = False,
    available_tools: list[str] | None = None,
) -> ToolPlan:
    """Decide whether this reply should enter the tool loop.

    Console-tunable knobs:
    - ``allow_autonomous``: evaluator / 自主插話 replies may use tools
    - ``require_trigger``: legacy compatibility argument, ignored
    """
    tools = list(available_tools or ["web_search", "web_read", "find_member"])
    if not enabled:
        return ToolPlan(need=False, reason="tools_disabled")

    if autonomous:
        if not allow_autonomous:
            return ToolPlan(need=False, reason="autonomous_no_tools")
    elif not forced_reply:
        return ToolPlan(need=False, reason="not_forced_reply")

    # Legacy argument is accepted for old console snapshots, never a phrase gate.
    reason = "gate_open"
    if autonomous and allow_autonomous:
        reason = "autonomous_gate_open"
    return ToolPlan(
        need=True,
        tool_names=tools,
        reason=reason,
    )
