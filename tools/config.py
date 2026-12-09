"""Environment defaults for the tools layer."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


from kubot.utils import parse_bool as _parse_bool


@dataclass(frozen=True)
class ToolsConfig:
    enabled: bool = False
    max_rounds: int = 3
    episode_ttl_seconds: int = 600
    max_result_chars: int = 4000


def load_tools_config(environ: Mapping[str, str] | None = None) -> ToolsConfig:
    env = environ if environ is not None else os.environ
    try:
        max_rounds = max(1, min(5, int(env.get("TOOLS_MAX_ROUNDS", "3"))))
    except ValueError:
        max_rounds = 1
    try:
        ttl = max(60, int(env.get("TOOLS_EPISODE_TTL_SECONDS", "600")))
    except ValueError:
        ttl = 600
    return ToolsConfig(
        enabled=_parse_bool(env.get("TOOLS_ENABLED"), False),
        max_rounds=max_rounds,
        episode_ttl_seconds=ttl,
    )
