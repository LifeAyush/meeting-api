# Meeting API

[![ci](https://github.com/LifeAyush/meeting-api/actions/workflows/ci.yml/badge.svg)](https://github.com/LifeAyush/meeting-api/actions/workflows/ci.yml)

https://github.com/LifeAyush/meeting-api

FastAPI service that accepts meeting audio over a WebSocket, transcribes it with Whisper, matches speakers with Resemblyzer voice embeddings, stores transcripts in SQLite, and produces a summary with action items.

The server does **not** require a GPU. Demo defaults use Whisper `tiny` and `SUMMARY_MODE=mock` (no OpenAI key).

## What it does

- **REST** — create/get meetings, list transcripts, create/get summaries (`/api/v1/...`)
- **Stream audio** — `ws://localhost:8000/ws/meetings/{meeting_id}` accepts binary messages; each one must be a complete WAV file (for example a few seconds of audio), and each gets one transcript line back
- **Whisper transcription** — model from `WHISPER_MODEL` (default `tiny`; use `base` for higher quality)
- **Speaker matching** — each message gets one speaker label, a random id such as `1fb40963`, matched by voice against earlier messages in the same meeting. A message with two people talking still gets one label (this is not full pyannote diarization)
- **Summary** — mock template by default, or OpenAI JSON summary + action items when `SUMMARY_MODE=openai`. The mock only previews the transcript and returns one fixed action item. Posting again rewrites the summary if there is new transcript text

## Requirements

- Python 3.11+
- [ffmpeg](https://ffmpeg.org/) on `PATH` (Whisper)
- A C compiler (Resemblyzer's `webrtcvad` dependency is built from source)
- Network access on the first upload: Whisper downloads its model then (`tiny` is about 76 MB)
- Optional: `OPENAI_API_KEY` when using OpenAI summaries

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python scripts/gen_fixture_wav.py
uvicorn app.main:app --reload --env-file .env
```

In another terminal:

```bash
python scripts/demo.py
```

That creates a meeting, uploads `fixtures/demo.wav`, prints transcripts, and returns a mock summary with action items. `demo.wav` is a one second test tone, so it checks the plumbing and its transcript means nothing. For real speech use `python scripts/demo.py --wav your.wav`.

### Docker

```bash
python scripts/gen_fixture_wav.py
docker compose up --build
python scripts/demo.py
```

The port is published on `127.0.0.1` only. Compose reads `SUMMARY_MODE` and `OPENAI_API_KEY` from `.env` if present.

Health: `GET /health` → `{"status":"ok"}`.

## Configuration

See [`.env.example`](.env.example).

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./meetings.db` | SQLAlchemy URL |
| `WHISPER_MODEL` | `tiny` | Whisper checkpoint name |
| `SUMMARY_MODE` | `mock` | `mock` or `openai` |
| `OPENAI_API_KEY` | empty | Required for `SUMMARY_MODE=openai` |
| `CORS_ALLOW_ORIGINS` | empty | Browser origins allowed to call the API, comma separated. Empty means none |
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
| `1008` | Policy violation | The meeting does not exist, or its total audio would exceed `WS_MAX_MEETING_BYTES` |
| `1003` | Unsupported data | A text message, or a chunk that is not a readable WAV (bad or cut-off header, or no audio). If only the audio part is cut short, what is there is transcribed |

Chunks already accepted are still transcribed and stored after the connection closes, whichever side closed it, and are sent to anyone else connected to the meeting. If a chunk fails, the sender gets `{"meeting_id": "...", "error": "chunk could not be processed"}`, the details are logged, and the next chunk carries on.

**Backpressure, not rejection.** Accepted chunks go through a bounded queue (`WS_QUEUE_SIZE`) to the transcription worker. When the queue is full the reader waits instead of reading more from the socket, so TCP flow control slows the client and memory stays bounded. I chose this over closing the socket on a full queue because a briefly slow transcription (for example a long Whisper call) is normal and shouldn't kill a live meeting, and no audio is lost. The cost is that a client sending faster than Whisper can transcribe is slowed to Whisper's speed; the per-meeting byte limit is what caps how much a client can push in total. Transcription and speaker matching run in worker threads so the event loop keeps serving other connections. Whisper handles one chunk at a time for the whole process, so meetings running at once share its speed.

### Logging and request IDs

Every HTTP response carries an `X-Request-ID` header. If the client sends one (up to 128 printable characters, no spaces) it is echoed back; otherwise the API generates one. The id is attached to every log line emitted while the request is handled.

Each WebSocket connection gets its own `session_id`, logged with the `meeting_id` on connect, on each received chunk (at `DEBUG`) and on disconnect.

JSON log lines look like:

```json
{"timestamp": "...", "level": "INFO", "logger": "app.request", "message": "GET /health -> 200 in 0.4 ms", "request_id": "..."}
```

### Latency metrics

`GET /metrics` returns plain JSON with the count and p50/p95 latency (milliseconds, nearest-rank) for each pipeline stage, overall and per meeting. No extra dependency; counters live in process memory (last 1000 samples per stage, overall and for the 100 most recently started meetings) and reset on restart.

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

**Measured numbers:** none published yet. Run the demo, then read `GET /metrics`.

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

A summary request returns `503` if `SUMMARY_MODE=openai` has no key, and `502` if OpenAI fails. Transcript and summary times are UTC.

## Limits and privacy

- **No authentication.** Anyone who can reach the port can create meetings, and can read any meeting whose id they know; `GET /metrics` lists recent ids. Keep it on your own machine or put it behind something that checks who is calling.
- Audio is written to a temporary file while it is processed, then deleted. Transcripts and summaries stay in the SQLite file as plain text, and there is no delete endpoint.
- `SUMMARY_MODE=openai` sends the full transcript to OpenAI. Everything else runs locally.
- Speaker labels are approximate. Two people with similar voices can share a label, and a very short clip can get a new one. Accuracy has not been measured on real meetings.
- Speaker labels and per-meeting audio totals live in memory. After a restart the same person gets a new label. Run a single server process.

## Checks

```bash
pytest -q
```

CI runs pytest with Whisper, the voice encoder and OpenAI mocked, so it does not measure transcription or speaker accuracy. A manual WebSocket uploader remains at `testing/websocket_audio_chunk_upload_check.py` (originally contributed in the AniketMonty test commit).

## License

[MIT](LICENSE)

---

Building something similar, or stuck on streaming audio or speech pipelines? Happy to dig in with you: [grab 30 min](https://cal.com/ayush-patil-s2zg3v/30min).
