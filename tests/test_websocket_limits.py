from __future__ import annotations

import asyncio
import json
import time

import pytest
from starlette.websockets import WebSocketDisconnect

from tests.test_websocket_and_summary import _sine_wav_bytes


def _meeting(client) -> str:
    return client.post("/api/v1/meetings/", json={"title": "limits"}).json()["id"]


def _expect_close(websocket) -> WebSocketDisconnect:
    with pytest.raises(WebSocketDisconnect) as exc:
        websocket.receive_text()
    return exc.value


def test_oversize_message_is_closed_with_1009(client, monkeypatch):
    monkeypatch.setenv("WS_MAX_MESSAGE_BYTES", "1000")
    with client.websocket_connect(f"/ws/meetings/{_meeting(client)}") as ws:
        ws.send_bytes(_sine_wav_bytes())  # ~8 KB
        closed = _expect_close(ws)
    assert closed.code == 1009
    assert "WS_MAX_MESSAGE_BYTES" in closed.reason


def test_per_meeting_audio_limit_is_enforced(client, monkeypatch):
    chunk = _sine_wav_bytes()
    monkeypatch.setenv("WS_MAX_MEETING_BYTES", str(len(chunk) * 2 + 10))
    with client.websocket_connect(f"/ws/meetings/{_meeting(client)}") as ws:
        for _ in range(2):
            ws.send_bytes(chunk)
            assert json.loads(ws.receive_text())["text"] == "hello from fixture"
        ws.send_bytes(chunk)
        closed = _expect_close(ws)
    assert closed.code == 1008
    assert "limit" in closed.reason


def test_limit_spans_connections_to_same_meeting(client, monkeypatch):
    chunk = _sine_wav_bytes()
    monkeypatch.setenv("WS_MAX_MEETING_BYTES", str(len(chunk) + 10))
    meeting_id = _meeting(client)
    with client.websocket_connect(f"/ws/meetings/{meeting_id}") as ws:
        ws.send_bytes(chunk)
        ws.receive_text()
    with client.websocket_connect(f"/ws/meetings/{meeting_id}") as ws:
        ws.send_bytes(chunk)
        assert _expect_close(ws).code == 1008


@pytest.mark.parametrize(
    "payload",
    [b"definitely not audio", b"", _sine_wav_bytes()[:30], b"RIFF\x00\x00\x00\x00WAVEjunk"],
)
def test_malformed_chunk_is_rejected_with_1003(client, payload):
    with client.websocket_connect(f"/ws/meetings/{_meeting(client)}") as ws:
        ws.send_bytes(payload)
        closed = _expect_close(ws)
    assert closed.code == 1003
    assert closed.reason


def test_flooding_keeps_queue_bounded(client, monkeypatch):
    depths: list[int] = []

    class TrackingQueue(asyncio.Queue):
        def put_nowait(self, item):
            super().put_nowait(item)
            depths.append(self.qsize())

    monkeypatch.setenv("WS_QUEUE_SIZE", "2")
    monkeypatch.setattr("app.api.v1.websocket._new_queue", lambda n: TrackingQueue(maxsize=n))

    def slow_transcribe(path: str) -> str:
        time.sleep(0.02)
        return "slow"

    monkeypatch.setattr("app.api.v1.websocket.transcribe_file", slow_transcribe)

    chunk = _sine_wav_bytes(0.05)
    n = 25
    with client.websocket_connect(f"/ws/meetings/{_meeting(client)}") as ws:
        for _ in range(n):
            ws.send_bytes(chunk)
        texts = [json.loads(ws.receive_text())["text"] for _ in range(n)]
    assert texts == ["slow"] * n  # nothing dropped: backpressure, not loss
    assert len(depths) >= n
    assert max(depths) <= 2
