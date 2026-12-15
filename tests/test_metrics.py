from __future__ import annotations

import json

import pytest

from app.core import metrics
from tests.test_websocket_and_summary import _sine_wav_bytes

STAGES = ["receive", "transcribe", "speaker_match", "summarise"]


@pytest.fixture(autouse=True)
def _clean_metrics():
    metrics.reset()
    yield
    metrics.reset()


def test_metrics_empty_shape(client):
    body = client.get("/metrics").json()
    assert set(body) == {"stages", "meetings"}
    assert list(body["stages"]) == STAGES
    for stage in STAGES:
        assert body["stages"][stage] == {"count": 0, "p50_ms": None, "p95_ms": None}
    assert body["meetings"] == {}


def test_counters_update_after_mocked_run(client):
    meeting_id = client.post("/api/v1/meetings/", json={"title": "m"}).json()["id"]

    with client.websocket_connect(f"/ws/meetings/{meeting_id}") as ws:
        ws.send_bytes(_sine_wav_bytes())
        json.loads(ws.receive_text())
    assert client.post(f"/api/v1/summary/{meeting_id}").status_code == 200

    body = client.get("/metrics").json()
    for stage in STAGES:
        entry = body["stages"][stage]
        assert entry["count"] == 1, stage
        assert entry["p50_ms"] >= 0 and entry["p95_ms"] >= entry["p50_ms"]
        assert body["meetings"][meeting_id][stage]["count"] == 1


def test_percentiles_nearest_rank():
    for ms in range(1, 101):
        metrics.record("m1", "transcribe", ms / 1000)
    stage = metrics.snapshot()["stages"]["transcribe"]
    assert stage == {"count": 100, "p50_ms": 50.0, "p95_ms": 95.0}


def test_unknown_stage_rejected():
    with pytest.raises(ValueError):
        metrics.record("m1", "nope", 0.1)
