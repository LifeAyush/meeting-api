"""In-process per-stage latency metrics, exposed as plain JSON at GET /metrics.

Stages: receive -> transcribe -> speaker_match -> summarise. Samples are kept
in bounded windows, overall and for the most recently started meetings, so memory
stays flat on long-lived processes. No external dependency; counters reset when the process restarts.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Iterator

STAGES = ("receive", "transcribe", "speaker_match", "summarise")
MAX_SAMPLES = 1000  # per stage, overall and for each meeting
MAX_MEETINGS = 100  # oldest meetings drop out of the per-meeting breakdown

_lock = threading.Lock()


class _Window:
    def __init__(self) -> None:
        self.counts = dict.fromkeys(STAGES, 0)
        self.samples = {s: deque(maxlen=MAX_SAMPLES) for s in STAGES}

    def add(self, stage: str, seconds: float) -> None:
        self.counts[stage] += 1
        self.samples[stage].append(seconds)

    def summary(self) -> dict:
        return {s: _summarise_stage(self.counts[s], list(self.samples[s])) for s in STAGES}


_overall = _Window()
_meetings: dict[str, _Window] = {}


def record(meeting_id: str, stage: str, seconds: float) -> None:
    if stage not in STAGES:
        raise ValueError(f"unknown stage: {stage}")
    with _lock:
        if meeting_id not in _meetings:
            if len(_meetings) >= MAX_MEETINGS:
                del _meetings[next(iter(_meetings))]
            _meetings[meeting_id] = _Window()
        _meetings[meeting_id].add(stage, seconds)
        _overall.add(stage, seconds)


@contextmanager
def timed(meeting_id: str, stage: str) -> Iterator[None]:
    start = time.perf_counter()
    try:
        yield
    finally:
        record(meeting_id, stage, time.perf_counter() - start)


def reset() -> None:
    global _overall
    with _lock:
        _overall = _Window()
        _meetings.clear()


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
        return {
            "stages": _overall.summary(),
            "meetings": {meeting_id: window.summary() for meeting_id, window in _meetings.items()},
        }
