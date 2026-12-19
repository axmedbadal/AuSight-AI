"""Lightweight latency & stage-timing profiler for pipeline cycles."""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager


class PerformanceProfiler:
    """Measures execution latencies across pipeline stages."""

    def __init__(self) -> None:
        self._timings_ms: dict[str, list[float]] = defaultdict(list)

    @contextmanager
    def measure(self, stage: str) -> Iterator[None]:
        start = time.perf_counter()
        try:
            yield
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            self._timings_ms[stage].append(elapsed_ms)

    def summary(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for stage, vals in self._timings_ms.items():
            if not vals:
                continue
            out[stage] = {
                "count": float(len(vals)),
                "avg_ms": round(sum(vals) / len(vals), 3),
                "max_ms": round(max(vals), 3),
                "last_ms": round(vals[-1], 3),
            }
        return out
