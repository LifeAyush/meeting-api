from __future__ import annotations

import json
import logging
import time

from app.core.logging import JsonFormatter, meeting_id_var, request_id_var
from tests.test_websocket_and_summary import _sine_wav_bytes


def test_request_id_is_generated_when_missing(client):
    response = client.get("/health")
    request_id = response.headers["X-Request-ID"]
    assert len(request_id) == 32


def test_request_id_is_echoed(client):
    response = client.get("/health", headers={"X-Request-ID": "abc-123"})
    assert response.headers["X-Request-ID"] == "abc-123"


def test_unusable_request_id_is_replaced(client):
    response = client.get("/health", headers={"X-Request-ID": "x" * 500})
    assert response.headers["X-Request-ID"] != "x" * 500


def test_request_id_header_present_on_404(client):
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.headers["X-Request-ID"]


def test_log_records_carry_request_id(client, caplog):
    with caplog.at_level(logging.INFO, logger="app.request"):
        client.get("/health", headers={"X-Request-ID": "trace-me"})
    records = [r for r in caplog.records if r.name == "app.request"]
    assert records
    assert records[-1].request_id == "trace-me"
    assert "GET /health -> 200" in records[-1].getMessage()


def test_request_id_context_is_reset_after_request(client):
    client.get("/health", headers={"X-Request-ID": "once"})
    assert request_id_var.get() is None


def test_websocket_connect_and_disconnect_logged_with_session_id(client, caplog):
    meeting_id = client.post("/api/v1/meetings/", json={"title": "log"}).json()["id"]
    with caplog.at_level(logging.DEBUG, logger="app.websocket"):
        with client.websocket_connect(f"/ws/meetings/{meeting_id}") as ws:
            ws.send_bytes(_sine_wav_bytes())
            ws.receive_text()

    # The server side logs the disconnect on its own thread after the client
    # closes, so give it a moment instead of racing it.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        records = [r for r in caplog.records if r.name == "app.websocket"]
        messages = [r.getMessage() for r in records]
        if "websocket disconnected" in messages:
            break
        time.sleep(0.02)

    assert "websocket connected" in messages
    assert "websocket disconnected" in messages
    assert any(m.startswith("chunk received") for m in messages)

    session_ids = {r.session_id for r in records}
    assert len(session_ids) == 1 and None not in session_ids
    assert {r.meeting_id for r in records} == {meeting_id}
    chunk = next(r for r in records if r.getMessage().startswith("chunk received"))
    assert chunk.levelno == logging.DEBUG


def test_json_formatter_output():
    request_token = request_id_var.set("req-1")
    meeting_token = meeting_id_var.set("m-1")
    try:
        record = logging.getLogger("t").makeRecord(
            "t", logging.WARNING, __file__, 1, "hello %s", ("world",), None
        )
        record.request_id = request_id_var.get()
        record.session_id = None
        record.meeting_id = meeting_id_var.get()
        line = JsonFormatter().format(record)
    finally:
        request_id_var.reset(request_token)
        meeting_id_var.reset(meeting_token)

    payload = json.loads(line)
    assert payload["level"] == "WARNING"
    assert payload["message"] == "hello world"
    assert payload["request_id"] == "req-1"
    assert payload["meeting_id"] == "m-1"
    assert "session_id" not in payload
    assert "timestamp" in payload


def test_text_format_setting(monkeypatch):
    from app.core.logging import configure_logging

    monkeypatch.setenv("LOG_FORMAT", "text")
    configure_logging()
    handler = next(h for h in logging.getLogger().handlers if h.get_name() == "meeting-api")
    assert not isinstance(handler.formatter, JsonFormatter)

    monkeypatch.setenv("LOG_FORMAT", "json")
    configure_logging()
    handler = next(h for h in logging.getLogger().handlers if h.get_name() == "meeting-api")
    assert isinstance(handler.formatter, JsonFormatter)
