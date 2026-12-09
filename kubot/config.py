"""Validated, atomic runtime settings for the minimal core."""
from __future__ import annotations

import json
import math
import os
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from kubot.utils import parse_bool, parse_id_set
from persona.governor import GovernorConfig
from persona.instructions import normalize_persona_preset, resolve_persona_instruction
from evaluator.instructions import build_evaluator_system_instruction


@dataclass
class RuntimeConfig:
    muted: bool = False
    persona_preset: str = "en"
    persona_instruction: str = ""
    evaluator_instruction: str = ""
    evaluator_talkativeness: int = 2
    evaluator_debounce_seconds: float = 5.0
    evaluator_engaged_debounce_seconds: float = 2.0
    evaluator_max_wait_seconds: float = 15.0
    autonomous_enabled: bool = False
    autonomous_shadow_mode: bool = True
    autonomous_channel_ids: set[int] = field(default_factory=set)
    evaluate_mentions: bool = True
    reply_to_other_bots: bool = False
    history_max_messages: int = 50
    history_max_age_minutes: int = 120
    main_model: str = "deepseek/deepseek-v4.1-flash"
    evaluator_model: str = "deepseek/deepseek-v4.1-flash"
    consolidation_model: str = "deepseek/deepseek-v4.1-flash"
    embedding_model: str = "openai/text-embedding-3-small"
    tools_enabled: bool = False
    tools_allow_autonomous: bool = True
    channel_cooldown_seconds: float = 30.0
    global_cooldown_seconds: float = 5.0
    channel_rate_limit: int = 4
    global_rate_limit: int = 20

    def __post_init__(self):
        self._lock = threading.Lock()
        self._path = Path("kubot_config.json")

    @classmethod
    def from_env(cls, env=None, path=None):
        env = os.environ if env is None else env
        config = cls()
        config._path = Path(path or env.get("KUBOT_CONFIG_PATH") or (
            "/data/kubot_config.json" if env.get("RAILWAY_VOLUME_MOUNT_PATH") == "/data" else "kubot_config.json"
        ))
        patch = {f.name: env[f.name.upper()] for f in fields(cls) if f.name.upper() in env}
        if env.get("MODEL_BACKEND", "openrouter").lower() == "gemini":
            for name in ("main_model", "evaluator_model", "consolidation_model"):
                patch.setdefault(name, "gemini::cloud/gemini-3.8-flash")
            patch.setdefault("embedding_model", "gemini-embedding-001")
        config.update(patch, persist=False)
        config.load_overlay()
        return config

    def load_overlay(self):
        if self._path.exists():
            overlay = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(overlay, dict):
                raise ValueError("configuration must be an object")
            # Old configuration keys are deliberately not restored.
            allowed = {f.name for f in fields(self)} | {"governor"}
            self.update({k: v for k, v in overlay.items() if k in allowed}, persist=False)

    def update(self, patch, *, persist=True):
        patch = dict(patch)
        governor = patch.pop("governor", {})
        governor_names = {"channel_cooldown_seconds", "global_cooldown_seconds", "channel_rate_limit", "global_rate_limit"}
        if not isinstance(governor, dict) or set(governor) - governor_names:
            raise ValueError("invalid governor settings")
        patch.update(governor)
        defaults = RuntimeConfig()
        allowed = {f.name for f in fields(self)}
        if set(patch) - allowed:
            raise ValueError("unknown configuration field")
        converted = {}
        bounds = {"evaluator_talkativeness": (0, 4), "history_max_messages": (10, 200), "history_max_age_minutes": (15, 1440)}
        for key, value in patch.items():
            default = getattr(defaults, key)
            if key == "autonomous_channel_ids":
                value = parse_id_set(value)
            elif isinstance(default, bool):
                if not isinstance(value, bool) and str(value).lower() not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
                    raise ValueError(f"invalid boolean: {key}")
                value = parse_bool(value)
            elif isinstance(default, (int, float)):
                value = type(default)(value)
                if not math.isfinite(value):
                    raise ValueError(f"invalid number: {key}")
                if key in bounds:
                    value = max(bounds[key][0], min(bounds[key][1], value))
                else:
                    value = max(1 if key.endswith("rate_limit") else 0, value)
            else:
                value = str(value).strip()
            if key == "persona_preset":
                value = normalize_persona_preset(value) or "en"
            converted[key] = value
        with self._lock:
            previous = {key: getattr(self, key) for key in converted}
            for key, value in converted.items():
                setattr(self, key, value)
            try:
                if persist:
                    self._save_locked()
            except Exception:
                for key, value in previous.items():
                    setattr(self, key, value)
                raise
            return self._dict_locked()

    def _dict_locked(self):
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        data["autonomous_channel_ids"] = sorted(data["autonomous_channel_ids"])
        data["governor"] = {k: data[k] for k in ("channel_cooldown_seconds", "global_cooldown_seconds", "channel_rate_limit", "global_rate_limit")}
        return data

    def to_dict(self):
        with self._lock:
            return self._dict_locked()

    def _save_locked(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(self._path.suffix + ".tmp")
        temporary.write_text(json.dumps(self._dict_locked(), indent=2), encoding="utf-8")
        temporary.replace(self._path)

    def save(self):
        with self._lock:
            self._save_locked()

    def resolved_persona_instruction(self):
        with self._lock:
            return resolve_persona_instruction(self.persona_instruction, preset=self.persona_preset)

    def evaluator_system_instruction(self):
        with self._lock:
            return build_evaluator_system_instruction(self.evaluator_instruction, talkativeness=self.evaluator_talkativeness)

    def governor_config(self):
        with self._lock:
            return GovernorConfig(**{k: getattr(self, k) for k in asdict(GovernorConfig()) if hasattr(self, k)})
