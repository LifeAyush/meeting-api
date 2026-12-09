# Meeting API

[![ci](https://github.com/LifeAyush/meeting-api/actions/workflows/ci.yml/badge.svg)](https://github.com/LifeAyush/meeting-api/actions/workflows/ci.yml)

https://github.com/LifeAyush/meeting-api

FastAPI service that accepts meeting audio over a WebSocket, transcribes it with Whisper, matches speakers with Resemblyzer voice embeddings, stores transcripts in SQLite, and produces a summary with action items.

The server does **not** require a GPU. Demo defaults use Whisper `tiny` and `SUMMARY_MODE=mock` (no OpenAI key).

## What it does

- **REST** — create/get meetings, list transcripts, create/get summaries (`/api/v1/...`)
- **Stream audio** — `ws://localhost:8000/ws/meetings/{meeting_id}` accepts raw WAV bytes
- **Whisper transcription** — model from `WHISPER_MODEL` (default `tiny`; use `base` for higher quality)
- **Speaker matching** — Resemblyzer embeddings compared per meeting (not full pyannote diarization)
- **Summary** — mock template by default, or OpenAI JSON summary + action items when `SUMMARY_MODE=openai`

## Requirements

- Python 3.11+
- [ffmpeg](https://ffmpeg.org/) on `PATH` (Whisper)
- Optional: `OPENAI_API_KEY` when using OpenAI summaries

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python scripts/gen_fixture_wav.py
uvicorn app.main:app --reload
```

In another terminal:

```bash
python scripts/demo.py
```

That creates a meeting, uploads `fixtures/demo.wav`, prints transcripts, and returns a mock summary with action items.

### Docker

```bash
python scripts/gen_fixture_wav.py
docker compose up --build
python scripts/demo.py
```

Health: `GET /health` → `{"status":"ok"}`.

## Configuration

See [`.env.example`](.env.example).

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./meetings.db` | SQLAlchemy URL |
| `WHISPER_MODEL` | `tiny` | Whisper checkpoint name |
| `SUMMARY_MODE` | `mock` | `mock` or `openai` |
| `OPENAI_API_KEY` | empty | Required for `SUMMARY_MODE=openai` |
| `LOG_FORMAT` | `json` | `json` (one object per line) or `text` for local dev |
| `LOG_LEVEL` | `INFO` | Standard level name; `DEBUG` logs each WebSocket chunk |
| `WS_MAX_MESSAGE_BYTES` | `5242880` (5 MiB) | Largest single WebSocket audio message |
| `WS_MAX_MEETING_BYTES` | `104857600` (100 MiB) | Total audio accepted per meeting, across all connections, for the life of the process |
| `WS_QUEUE_SIZE` | `8` | Chunks buffered between the socket reader and transcription |

### WebSocket limits and backpressure

Each chunk is checked before it is queued. On a violation the server closes the socket with a close code and a reason string:

| Close code | Meaning | Trigger |
| --- | --- | --- |
| `1009` | Message too big | A single message is larger than `WS_MAX_MESSAGE_BYTES` |
| `1008` | Policy violation | The meeting's total audio would exceed `WS_MAX_MEETING_BYTES` |
| `1003` | Unsupported data | The chunk is not a readable WAV (bad header, truncated, or zero frames) |

Chunks already accepted are still transcribed and broadcast before the connection finishes closing.

**Backpressure, not rejection.** Accepted chunks go through a bounded queue (`WS_QUEUE_SIZE`) to the transcription worker. When the queue is full the reader waits instead of reading more from the socket, so TCP flow control slows the client and memory stays bounded. I chose this over closing the socket on a full queue because a briefly slow transcription (for example a long Whisper call) is normal and shouldn't kill a live meeting, and no audio is lost. The cost is that a client sending faster than Whisper can transcribe is slowed to Whisper's speed; the per-meeting byte limit is what caps how much a client can push in total. Transcription runs in a worker thread so the event loop keeps serving other connections while the queue is full.

### Logging and request IDs

Every HTTP response carries an `X-Request-ID` header. If the client sends one (up to 128 printable characters, no spaces) it is echoed back; otherwise the API generates one. The id is attached to every log line emitted while the request is handled.

Each WebSocket connection gets its own `session_id`, logged with the `meeting_id` on connect, on each received chunk (at `DEBUG`) and on disconnect.

JSON log lines look like:

```json
{"timestamp": "...", "level": "INFO", "logger": "app.request", "message": "GET /health -> 200 in 0.4 ms", "request_id": "..."}
```

### Latency metrics

`GET /metrics` returns plain JSON with the count and p50/p95 latency (milliseconds, nearest-rank) for each pipeline stage, overall and per meeting. No extra dependency; counters live in process memory (last 1000 samples per meeting and stage) and reset on restart.

| Stage | What is timed (per audio chunk, except `summarise`) |
|---|---|
| `receive` | Validation plus the wait for queue space. Grows when transcription falls behind (backpressure). |
| `speaker_match` | Speaker embedding and matching |
| `transcribe` | Whisper transcription |
| `summarise` | One `POST /api/v1/summary/{meeting_id}` call |

```json
{"stages": {"receive": {"count": 1, "p50_ms": 0.1, "p95_ms": 0.1}, "...": "..."},
 "meetings": {"<meeting_id>": {"receive": {"count": 1, "p50_ms": 0.1, "p95_ms": 0.1}, "...": "..."}}}
```

(The values above are placeholders showing the shape, not measurements.)

**Measured numbers:** none yet. The demo path (`scripts/demo.py`, Whisper `tiny`, `SUMMARY_MODE=mock`) could not be run where this was written, because the Whisper `tiny` weights could not be downloaded (outbound access to the model host was blocked). To get real numbers, run the demo on a machine with network access, then read `GET /metrics` and record the figures here with the machine they came from.

## API sketch

```bash
# Create meeting
curl -s -X POST http://localhost:8000/api/v1/meetings/ \
  -H 'Content-Type: application/json' \
  -d '{"title":"Weekly sync"}'

# List transcripts
curl -s http://localhost:8000/api/v1/transcripts/<meeting_id>

# Summarize (POST) / fetch (GET)
curl -s -X POST http://localhost:8000/api/v1/summary/<meeting_id>
```

Summary JSON shape:

```json
{
  "id": 1,
  "meeting_id": "...",
  "summary_text": "...",
  "action_items": [{"owner": "spk1", "task": "...", "due_hint": "this week"}],
  "created_at": "..."
}
```

## Checks

```bash
pytest -q
```

CI runs pytest with Whisper/encoder boundaries mocked (no large model download required for the default suite). A manual WebSocket uploader remains at `testing/websocket_audio_chunk_upload_check.py` (originally contributed in the AniketMonty test commit).

## License

[MIT](LICENSE)

---

Building something similar, or stuck on streaming audio or speech pipelines? Happy to dig in with you: [grab 30 min](https://cal.com/ayush-patil-s2zg3v/30min).
