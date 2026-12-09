"""Privacy-preserving counters for social feature rollout."""

from __future__ import annotations

import json
import logging
import os
import time
from collections import Counter, deque
from pathlib import Path
from threading import Lock
from typing import Any

logger = logging.getLogger(__name__)


class SocialMetrics:
    _ALLOWED = {
        "evaluator_reply",
        "evaluator_react",
        "evaluator_silent",
        "evaluator_error",
        "evaluator_clarify_cooldown",
        "memory_confirmed",
        "memory_rejected",
        "provider_error",
        "governor_blocked",
        "dropped_muted",
        "llm_calls",
        "reply_sent",
        "message_seen",
        "message_seen",
    }

    def __init__(
        self,
        latency_window: int = 200,
        *,
        path: str | os.PathLike[str] | None = None,
        save_interval: float = 1.0,
    ) -> None:
        if latency_window < 1:
            raise ValueError("latency_window must be at least 1")
        self._counts: Counter[str] = Counter()
        self._latencies: deque[float] = deque(maxlen=latency_window)
        self._lock = Lock()
        self.path = Path(path) if path else None
        self._save_interval = max(0.0, float(save_interval))
        self._dirty = False
        self._last_save_mono = 0.0
        if self.path is not None:
            self.load()

    def increment(self, name: str) -> None:
        if name not in self._ALLOWED:
            raise ValueError(f"unsupported metric: {name}")
        with self._lock:
            self._counts[name] += 1
            self._dirty = True
        self._maybe_save()

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return {name: self._counts[name] for name in sorted(self._ALLOWED)}

    def record_latency_ms(self, ms: float) -> None:
        if ms < 0:
            return
        with self._lock:
            self._latencies.append(float(ms))
            self._dirty = True
        self._maybe_save()

    def latency_snapshot(self) -> dict[str, float | int]:
        with self._lock:
            samples = list(self._latencies)
        if not samples:
            return {"count": 0, "avg_ms": 0.0, "p95_ms": 0.0, "last_ms": 0.0}
        ordered = sorted(samples)
        p95_index = min(len(ordered) - 1, int(len(ordered) * 0.95))
        return {
            "count": len(samples),
            "avg_ms": round(sum(samples) / len(samples), 1),
            "p95_ms": round(ordered[p95_index], 1),
            "last_ms": round(samples[-1], 1),
        }

    def reset(self) -> None:
        with self._lock:
            self._counts.clear()
            self._latencies.clear()
            self._dirty = False

    def load(self) -> bool:
        if self.path is None or not self.path.exists():
            return False
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if not isinstance(raw, dict):
            return False
        counts = raw.get("counts")
        latencies = raw.get("latencies")
        with self._lock:
            if isinstance(counts, dict):
                for name, value in counts.items():
                    if name not in self._ALLOWED:
                        continue
                    try:
                        self._counts[str(name)] = max(0, int(value))
                    except (TypeError, ValueError):
                        continue
            if isinstance(latencies, list):
                self._latencies.clear()
                for item in latencies:
                    try:
                        ms = float(item)
                    except (TypeError, ValueError):
                        continue
                    if ms < 0:
                        continue
                    self._latencies.append(ms)
            self._dirty = False
        return True

    def save(self, *, force: bool = True) -> bool:
        if self.path is None:
            return False
        with self._lock:
            if not force and not self._dirty:
                return False
            payload = self._payload_unlocked()
            self._dirty = False
            self._last_save_mono = time.monotonic()
        self._write(payload)
        return True

    def _payload_unlocked(self) -> dict[str, Any]:
        return {
            "counts": {name: self._counts[name] for name in sorted(self._ALLOWED)},
            "latencies": list(self._latencies),
        }

    def _maybe_save(self) -> None:
        if self.path is None:
            return
        now = time.monotonic()
        with self._lock:
            if not self._dirty:
                return
            if now - self._last_save_mono < self._save_interval:
                return
            payload = self._payload_unlocked()
            self._dirty = False
            self._last_save_mono = now
        try:
            self._write(payload)
        except OSError:
            logger.exception("Failed to persist social metrics")
            with self._lock:
                self._dirty = True

    def _write(self, payload: dict[str, Any]) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp_path, self.path)
