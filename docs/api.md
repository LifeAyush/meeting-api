# API

With the server running, interactive docs for the HTTP routes are at `http://localhost:8000/docs`.

| Request | Result |
| --- | --- |
| `GET /health` | `{"status": "ok"}` |
| `POST /api/v1/meetings/` | Creates a meeting. Body: `{"title": "..."}`, 1 to 300 characters |
| `GET /api/v1/meetings/{id}` | One meeting |
| `GET /api/v1/transcripts/{id}` | The meeting's transcript lines, oldest first |
| `POST /api/v1/summary/{id}` | Writes the summary, or returns the stored one if there is no newer transcript |
| `GET /api/v1/summary/{id}` | The stored summary |
| `GET /metrics` | Timings, see [configuration](configuration.md#metrics) |

An unknown meeting returns 404. `POST /api/v1/summary/{id}` returns 503 if `SUMMARY_MODE=openai` has no key, and 502 if the OpenAI request fails. Transcript and summary times are UTC.

```bash
curl -s -X POST http://localhost:8000/api/v1/meetings/ \
  -H 'Content-Type: application/json' \
  -d '{"title":"Weekly sync"}'
```

A summary looks like this:

```json
{
  "id": 1,
  "meeting_id": "...",
  "summary_text": "...",
  "action_items": [{"owner": "...", "task": "...", "due_hint": "..."}],
  "created_at": "..."
}
```

## Sending audio

Connect to `ws://localhost:8000/ws/meetings/{id}` and send binary messages. **Each message must be a complete WAV file**, such as a few seconds of audio with its own header. 16-bit and 24-bit PCM have been tried.

Each clip gets one reply, which goes to everyone connected to that meeting:

```json
{"id": 1, "meeting_id": "...", "speaker": "f989c42a", "timestamp": "...", "text": "..."}
```

If a clip fails, only the sender gets `{"meeting_id": "...", "error": "chunk could not be processed"}`. The details are logged and the next clip carries on.

The server closes the connection in these cases:

| Code | Cause |
| --- | --- |
| `1003` | A text message, or a clip that is not a readable WAV file |
| `1008` | The meeting does not exist, or its total audio would pass `WS_MAX_MEETING_BYTES` |
| `1009` | A clip is larger than `WS_MAX_MESSAGE_BYTES` |

If only the audio part of a WAV is cut short, the part that arrived is transcribed.

After a connection closes, from either side, clips already accepted are still transcribed and stored.

## When audio arrives faster than it can be transcribed

Accepted clips wait in a queue of `WS_QUEUE_SIZE`. When it is full, the server stops reading from that connection, which slows the client down instead of dropping audio or using more memory. Whisper handles one clip at a time for the whole process, so meetings running at once share its speed.

[`testing/websocket_audio_chunk_upload_check.py`](../testing/websocket_audio_chunk_upload_check.py) is a small client to start from.
