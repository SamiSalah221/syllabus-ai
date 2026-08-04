"""Request timing and in process metrics.

Enough to answer the questions that actually come up when something feels slow:
how many requests, how many failed, and how long the slow ones take. Deliberately
stdlib only. A real deployment would export Prometheus metrics instead, and the
shape here maps onto that when it is worth doing.
"""

import time
from collections import deque
from dataclasses import dataclass, field
from threading import Lock

# Enough samples to make a p95 meaningful without holding memory forever.
WINDOW = 500


@dataclass
class Stage:
    """One timed step within a request, for example retrieval or generation."""

    name: str
    ms: float


class Timer:
    """Collects per stage durations so a slow answer can be attributed."""

    def __init__(self) -> None:
        self.stages: list[Stage] = []

    def record(self, name: str, ms: float) -> None:
        self.stages.append(Stage(name, round(ms, 2)))

    def time(self, name: str):
        timer = self

        class _Scope:
            def __enter__(self):
                self.started = time.perf_counter()
                return self

            def __exit__(self, *exc):
                timer.record(name, (time.perf_counter() - self.started) * 1000)
                return False

        return _Scope()

    def as_dict(self) -> dict[str, float]:
        return {stage.name: stage.ms for stage in self.stages}


@dataclass
class Metrics:
    """Counters and a rolling latency window, safe to update from any thread."""

    requests: int = 0
    errors: int = 0
    by_path: dict[str, int] = field(default_factory=dict)
    _durations: deque = field(default_factory=lambda: deque(maxlen=WINDOW))
    _lock: Lock = field(default_factory=Lock)

    def record(self, path: str, status: int, ms: float) -> None:
        with self._lock:
            self.requests += 1
            if status >= 500:
                self.errors += 1
            self.by_path[path] = self.by_path.get(path, 0) + 1
            self._durations.append(ms)

    @staticmethod
    def _percentile(values: list[float], fraction: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        # Nearest rank, which is the honest choice for a small window.
        index = max(0, min(len(ordered) - 1, round(fraction * len(ordered)) - 1))
        return round(ordered[index], 2)

    def snapshot(self) -> dict:
        with self._lock:
            durations = list(self._durations)
            requests, errors = self.requests, self.errors
            by_path = dict(self.by_path)

        return {
            "requests": requests,
            "errors": errors,
            "error_rate": round(errors / requests, 4) if requests else 0.0,
            "latency_ms": {
                "samples": len(durations),
                "p50": self._percentile(durations, 0.50),
                "p95": self._percentile(durations, 0.95),
                "max": round(max(durations), 2) if durations else 0.0,
            },
            "by_path": dict(sorted(by_path.items(), key=lambda kv: -kv[1])),
        }

    def reset(self) -> None:
        with self._lock:
            self.requests = 0
            self.errors = 0
            self.by_path.clear()
            self._durations.clear()


metrics = Metrics()
