"""Tool registration and OpenAI-compatible schemas."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

ToolHandler = Callable[..., Awaitable[Any]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler
    timeout_seconds: float = 15.0


@dataclass
class ToolRegistry:
    _tools: dict[str, ToolSpec] = field(default_factory=dict)

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def list_specs(self) -> list[ToolSpec]:
        return [self._tools[name] for name in self.names()]

    def openai_tools(self, names: list[str] | None = None) -> list[dict[str, Any]]:
        selected = names if names is not None else self.names()
        out: list[dict[str, Any]] = []
        for name in selected:
            spec = self._tools.get(name)
            if spec is None:
                continue
            out.append(
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": spec.parameters,
                    },
                }
            )
        return out

    def public_catalog(self) -> list[dict[str, str]]:
        return [
            {"name": spec.name, "description": spec.description}
            for spec in self.list_specs()
        ]


def build_default_registry() -> ToolRegistry:
    from tools.packs.members import FIND_MEMBER_SPEC
    from tools.packs.web_search import WEB_SEARCH_SPEC
    from tools.packs.web_read import WEB_READ_SPEC
    registry = ToolRegistry()
    for spec in (WEB_SEARCH_SPEC, WEB_READ_SPEC, FIND_MEMBER_SPEC):
        registry.register(spec)
    return registry
