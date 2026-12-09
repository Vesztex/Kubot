"""Optional OpenRouter provider restrictions (shared by main bot and tools)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


def _parse_csv(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(part.strip() for part in raw.split(",") if part.strip())


@dataclass(frozen=True)
class OpenRouterProviderConfig:
    """Optional provider restrictions for OpenRouter requests."""

    only: tuple[str, ...] = ()
    ignore: tuple[str, ...] = ()

    def request_options(self) -> dict[str, dict[str, tuple[str, ...]]]:
        provider: dict[str, tuple[str, ...]] = {}
        if self.only:
            provider["only"] = self.only
        if self.ignore:
            provider["ignore"] = self.ignore
        return {"provider": provider} if provider else {}


def load_openrouter_provider_config(
    environ: Mapping[str, str] | None = None,
) -> OpenRouterProviderConfig:
    """Load optional OpenRouter provider restrictions from environment."""
    env = environ if environ is not None else os.environ
    only = _parse_csv(env.get("OPENROUTER_PROVIDER_ONLY"))
    ignore = _parse_csv(env.get("OPENROUTER_PROVIDER_IGNORE"))
    if only and ignore:
        raise ValueError(
            "OPENROUTER_PROVIDER_ONLY and OPENROUTER_PROVIDER_IGNORE "
            "cannot both be configured"
        )
    return OpenRouterProviderConfig(only=only, ignore=ignore)
