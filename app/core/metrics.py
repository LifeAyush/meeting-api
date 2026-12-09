"""In-process per-stage latency metrics, exposed as plain JSON at GET /metrics.

Stages: receive -> transcribe -> speaker_match -> summarise. Samples are kept
per meeting in a bounded window so memory stays flat on long-lived processes.
No external dependency; counters reset when the process restarts.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Iterator

STAGES = ("receive", "transcribe", "speaker_match", "summarise")
MAX_SAMPLES = 1000  # per (meeting, stage)

_lock = threading.Lock()
_counts: dict[str, dict[str, int]] = {}
_samples: dict[str, dict[str, deque[float]]] = {}


def record(meeting_id: str, stage: str, seconds: float) -> None:
    if stage not in STAGES:
        raise ValueError(f"unknown stage: {stage}")
    with _lock:
        counts = _counts.setdefault(meeting_id, {s: 0 for s in STAGES})
        samples = _samples.setdefault(meeting_id, {s: deque(maxlen=MAX_SAMPLES) for s in STAGES})
        counts[stage] += 1
        samples[stage].append(seconds)


@contextmanager
def timed(meeting_id: str, stage: str) -> Iterator[None]:
    start = time.perf_counter()
    try:
        yield
    finally:
        record(meeting_id, stage, time.perf_counter() - start)


def reset() -> None:
    with _lock:
        _counts.clear()
        _samples.clear()


def _percentile(sorted_values: list[float], q: float) -> float:
    """Nearest-rank percentile of an already sorted, non-empty list."""
    rank = max(1, math.ceil(q * len(sorted_values)))
    return sorted_values[rank - 1]


def _summarise_stage(count: int, values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"count": count, "p50_ms": None, "p95_ms": None}
    ordered = sorted(values)
    return {
        "count": count,
        "p50_ms": round(_percentile(ordered, 0.50) * 1000, 3),
        "p95_ms": round(_percentile(ordered, 0.95) * 1000, 3),
    }


def snapshot() -> dict:
    """Counts and p50/p95 (milliseconds) per stage, overall and per meeting."""
    with _lock:
        per_meeting = {
            meeting_id: {
                stage: _summarise_stage(counts[stage], list(_samples[meeting_id][stage]))
                for stage in STAGES
            }
            for meeting_id, counts in _counts.items()
        }
        overall = {}
        for stage in STAGES:
            merged = [v for m in _samples.values() for v in m[stage]]
            total = sum(c[stage] for c in _counts.values())
            overall[stage] = _summarise_stage(total, merged)
    return {"stages": overall, "meetings": per_meeting}
