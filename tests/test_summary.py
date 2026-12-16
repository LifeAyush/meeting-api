from __future__ import annotations

import json
from functools import partial

import httpx
import openai
import pytest

from tests.test_websocket_and_summary import _sine_wav_bytes


def _meeting(client) -> str:
    return client.post("/api/v1/meetings/", json={"title": "s"}).json()["id"]


def _speak(client, meeting_id: str) -> None:
    with client.websocket_connect(f"/ws/meetings/{meeting_id}") as ws:
        ws.send_bytes(_sine_wav_bytes())
        ws.receive_text()


def test_summary_is_refreshed_only_when_there_is_new_audio(client):
    meeting_id = _meeting(client)
    url = f"/api/v1/summary/{meeting_id}"
    empty = client.post(url).json()
    assert "No transcript" in empty["summary_text"]

    _speak(client, meeting_id)
    first = client.post(url).json()
    assert "1 transcript segment" in first["summary_text"]
    assert client.post(url).json() == first

    _speak(client, meeting_id)
    second = client.post(url).json()
    assert "2 transcript segment" in second["summary_text"]
    assert second["id"] == first["id"]
    assert client.get(url).json() == second


def test_openai_mode_without_a_key_is_an_error_not_a_mock(client, monkeypatch):
    monkeypatch.setenv("SUMMARY_MODE", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    meeting_id = _meeting(client)
    _speak(client, meeting_id)
    response = client.post(f"/api/v1/summary/{meeting_id}")
    assert response.status_code == 503
    assert "OPENAI_API_KEY" in response.json()["detail"]
    assert client.get(f"/api/v1/summary/{meeting_id}").status_code == 404


@pytest.fixture()
def fake_openai(monkeypatch):
    """The real OpenAI client with its network replaced by a canned reply."""
    reply = {"status": 200, "content": ""}

    def handle(request: httpx.Request) -> httpx.Response:
        message = {"role": "assistant", "content": reply["content"]}
        choice = {"index": 0, "finish_reason": "stop", "message": message}
        body = {"id": "x", "object": "chat.completion", "created": 0, "model": "m"}
        return httpx.Response(reply["status"], json={**body, "choices": [choice]})

    http_client = httpx.Client(transport=httpx.MockTransport(handle))
    monkeypatch.setattr("openai.OpenAI", partial(openai.OpenAI, http_client=http_client))
    monkeypatch.setenv("SUMMARY_MODE", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    return reply


def test_openai_reply_becomes_summary_and_action_items(client, fake_openai):
    fake_openai["content"] = json.dumps(
        {"summary_text": "Budget agreed.", "action_items": [{"owner": "a", "task": "t", "due_hint": 5}]}
    )
    meeting_id = _meeting(client)
    _speak(client, meeting_id)
    body = client.post(f"/api/v1/summary/{meeting_id}").json()
    assert body["summary_text"] == "Budget agreed."
    assert body["action_items"] == [{"owner": "a", "task": "t", "due_hint": "5"}]


def test_openai_failure_is_a_502_and_is_not_stored(client, fake_openai):
    fake_openai["status"] = 401
    meeting_id = _meeting(client)
    _speak(client, meeting_id)
    assert client.post(f"/api/v1/summary/{meeting_id}").status_code == 502
    assert client.get(f"/api/v1/summary/{meeting_id}").status_code == 404
