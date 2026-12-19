"""Fail-safe feed health monitor defaulting to DEGRADED until fresh data arrives."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


class FeedState(str, Enum):
    """Health state for a market or sentiment feed."""

    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    DOWN = "DOWN"


@dataclass
class SourceHealth:
    """Tracked status for a single provider or instrument feed."""

    name: str
    state: FeedState = FeedState.DEGRADED
    last_success_utc: datetime | None = None
    last_error_utc: datetime | None = None
    last_error_message: str = ""
    consecutive_failures: int = 0
    total_requests: int = 0
    total_failures: int = 0
    latency_ms: float = 0.0
    extra: dict[str, str] = field(default_factory=dict)


class FeedHealthMonitor:
    """Tracks data feed freshness and fails safe to DEGRADED."""

    def __init__(self, max_stale_seconds: float = 120.0, failure_threshold: int = 3) -> None:
        self.max_stale_seconds = max_stale_seconds
        self.failure_threshold = failure_threshold
        self._sources: dict[str, SourceHealth] = {}

    def register(self, name: str) -> SourceHealth:
        """Register a feed source in default DEGRADED state."""
        if name not in self._sources:
            self._sources[name] = SourceHealth(name=name, state=FeedState.DEGRADED)
        return self._sources[name]

    def record_success(self, name: str, latency_ms: float = 0.0, now_utc: datetime | None = None) -> None:
        """Mark a feed as HEALTHY after receiving fresh data."""
        src = self.register(name)
        ts = now_utc or datetime.now(timezone.utc)
        src.last_success_utc = ts
        src.consecutive_failures = 0
        src.total_requests += 1
        src.latency_ms = latency_ms
        src.state = FeedState.HEALTHY

    def record_failure(self, name: str, error: str, now_utc: datetime | None = None) -> None:
        """Record a feed failure; transitions to DEGRADED then DOWN."""
        src = self.register(name)
        ts = now_utc or datetime.now(timezone.utc)
        src.last_error_utc = ts
        src.last_error_message = error
        src.consecutive_failures += 1
        src.total_requests += 1
        src.total_failures += 1
        src.state = FeedState.DOWN if src.consecutive_failures >= self.failure_threshold else FeedState.DEGRADED

    def get_state(self, name: str, now_utc: datetime | None = None) -> FeedState:
        """Return current state; unregistered or stale feeds return DEGRADED (fail-safe)."""
        if name not in self._sources:
            return FeedState.DEGRADED
        src = self._sources[name]
        if src.state == FeedState.DOWN:
            return FeedState.DOWN
        if src.last_success_utc is None:
            return FeedState.DEGRADED
        ts = now_utc or datetime.now(timezone.utc)
        age = (ts - src.last_success_utc).total_seconds()
        if age > self.max_stale_seconds:
            return FeedState.DEGRADED
        return src.state

    def is_healthy(self, name: str, now_utc: datetime | None = None) -> bool:
        """Return True only when the feed is actively HEALTHY and fresh."""
        return self.get_state(name, now_utc=now_utc) == FeedState.HEALTHY

    def summary(self, now_utc: datetime | None = None) -> dict[str, dict[str, object]]:
        """Serialize feed health summary for the dashboard API."""
        out: dict[str, dict[str, object]] = {}
        for name, src in self._sources.items():
            state = self.get_state(name, now_utc=now_utc)
            out[name] = {
                "state": state.value,
                "last_success_utc": src.last_success_utc.isoformat() if src.last_success_utc else None,
                "last_error_utc": src.last_error_utc.isoformat() if src.last_error_utc else None,
                "last_error_message": src.last_error_message,
                "consecutive_failures": src.consecutive_failures,
                "total_requests": src.total_requests,
                "total_failures": src.total_failures,
                "latency_ms": round(src.latency_ms, 2),
            }
        return out
