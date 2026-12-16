"""Failure cases: disconnects, bad chunks, concurrent meetings, unknown meetings."""

from __future__ import annotations

import asyncio
import io
import json
import threading
import time
import uuid
import wave

import numpy as np
import pytest
from starlette.websockets import WebSocketDisconnect

from app.api.v1.websocket import websocket_endpoint
from app.core import metrics
from app.services.diarization import _wav_bytes_to_array, match_speaker
from tests.test_websocket_and_summary import _sine_wav_bytes


def _meeting(client) -> str:
    return client.post("/api/v1/meetings/", json={"title": "r"}).json()["id"]


def _texts(client, meeting_id: str) -> list[str]:
    return [row["text"] for row in client.get(f"/api/v1/transcripts/{meeting_id}").json()]


def test_chunks_sent_before_a_disconnect_are_still_transcribed(client, monkeypatch):
    # Calls the endpoint directly: TestClient cancels it on exit, a real server does not.
    class GoneClient:
        def __init__(self, chunks):
            self.messages = [{"type": "websocket.receive", "bytes": c} for c in chunks]
            self.messages.append({"type": "websocket.disconnect", "code": 1000})

        async def accept(self):
            pass

        async def receive(self):
            return self.messages.pop(0)

    def slow_transcribe(path: str) -> str:
        time.sleep(0.02)
        return "kept"

    monkeypatch.setattr("app.api.v1.websocket.transcribe_file", slow_transcribe)
    meeting_id = _meeting(client)
    asyncio.run(websocket_endpoint(GoneClient([_sine_wav_bytes()] * 4), meeting_id))
    assert _texts(client, meeting_id) == ["kept"] * 4


def test_failed_chunk_is_reported_and_the_next_one_still_works(client, monkeypatch):
    calls = []

    def flaky_transcribe(path: str) -> str:
        calls.append(path)
        if len(calls) == 1:
            raise RuntimeError("secret detail")
        return "second"

    monkeypatch.setattr("app.api.v1.websocket.transcribe_file", flaky_transcribe)
    meeting_id = _meeting(client)
    with client.websocket_connect(f"/ws/meetings/{meeting_id}") as ws:
        ws.send_bytes(_sine_wav_bytes())
        ws.send_bytes(_sine_wav_bytes())
        first = json.loads(ws.receive_text())
        second = json.loads(ws.receive_text())
    assert first == {"meeting_id": meeting_id, "error": "chunk could not be processed"}
    assert second["text"] == "second"
    assert _texts(client, meeting_id) == ["second"]


def test_text_message_is_closed_with_1003(client):
    with client.websocket_connect(f"/ws/meetings/{_meeting(client)}") as ws:
        ws.send_text("hello")
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
    assert exc.value.code == 1003


def test_unknown_meeting_is_refused_everywhere(client):
    missing = str(uuid.uuid4())
    with client.websocket_connect(f"/ws/meetings/{missing}") as ws:
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
    assert (exc.value.code, exc.value.reason) == (1008, "unknown meeting")
    assert client.get(f"/api/v1/transcripts/{missing}").status_code == 404
    assert client.post(f"/api/v1/summary/{missing}").status_code == 404


def test_speaker_embedding_does_not_run_on_the_event_loop(client, monkeypatch):
    seen = {}

    def embed(data: bytes) -> np.ndarray:
        seen["embed"] = threading.get_ident()
        return np.ones(256, dtype=np.float32)

    async def broadcast(meeting_id, message):
        seen["loop"] = threading.get_ident()
        await original(meeting_id, message)

    from app.api.v1 import websocket as module

    original = module.broadcast
    monkeypatch.setattr(module, "get_speaker_embeddings", embed)
    monkeypatch.setattr(module, "broadcast", broadcast)
    with client.websocket_connect(f"/ws/meetings/{_meeting(client)}") as ws:
        ws.send_bytes(_sine_wav_bytes())
        ws.receive_text()
    assert seen["embed"] != seen["loop"]


def test_whisper_model_is_used_by_one_thread_at_a_time(monkeypatch):
    from app.core import whisper as module

    class Model:
        active = 0
        peak = 0

        def transcribe(self, path: str) -> dict:
            Model.active += 1
            Model.peak = max(Model.peak, Model.active)
            time.sleep(0.02)
            Model.active -= 1
            return {"text": " hi "}

    monkeypatch.setattr(module, "_model", Model())
    threads = [threading.Thread(target=module.transcribe_file, args=("x",)) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert Model.peak == 1


def test_speaker_goes_to_the_best_match_not_the_first():
    first = np.array([1.0, 0.0], dtype=np.float32)
    second = np.array([0.6, 0.8], dtype=np.float32)
    speakers: dict = {}
    a = match_speaker(first, speakers)
    b = match_speaker(second, speakers)
    assert a != b
    # 0.80 similar to the first speaker, 0.96 to the second: both pass 0.75.
    assert match_speaker(np.array([0.8, 0.6], dtype=np.float32), speakers) == b


def test_24_bit_wav_is_decoded():
    samples = [0, 4194304, -4194304, 8388607]
    buffer = io.BytesIO()
    with wave.open(buffer, "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(3)
        wf.setframerate(16_000)
        wf.writeframes(b"".join(s.to_bytes(3, "little", signed=True) for s in samples))
    audio, _ = _wav_bytes_to_array(buffer.getvalue())
    np.testing.assert_allclose(audio, [0, 0.5, -0.5, 1.0], atol=1e-6)


def test_metrics_keep_a_bounded_number_of_meetings():
    metrics.reset()
    for n in range(metrics.MAX_MEETINGS + 5):
        metrics.record(f"m{n}", "transcribe", 0.001)
    snapshot = metrics.snapshot()
    metrics.reset()
    assert len(snapshot["meetings"]) == metrics.MAX_MEETINGS
    assert "m0" not in snapshot["meetings"]
    assert snapshot["stages"]["transcribe"]["count"] == metrics.MAX_MEETINGS + 5


@pytest.mark.parametrize("title", ["", "x" * 301])
def test_meeting_title_length_is_checked(client, title):
    assert client.post("/api/v1/meetings/", json={"title": title}).status_code == 422


def test_other_websites_cannot_read_the_api_by_default(client):
    response = client.get("/metrics", headers={"Origin": "https://example.com"})
    assert "access-control-allow-origin" not in response.headers
