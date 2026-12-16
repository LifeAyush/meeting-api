# Configuration

Settings are environment variables. Locally, copy [`.env.example`](../.env.example) to `.env` and start the server with `--env-file .env`; the server does not read `.env` by itself.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./meetings.db` | SQLAlchemy URL. Only SQLite has been tried |
| `WHISPER_MODEL` | `tiny` | Whisper model name, such as `tiny` or `base`. Bigger models are slower and need more memory |
| `SUMMARY_MODE` | `mock` | `mock` or `openai` |
| `OPENAI_API_KEY` | empty | Required when `SUMMARY_MODE=openai` |
| `CORS_ALLOW_ORIGINS` | empty | Browser origins allowed to call the API, comma separated. Empty means none |
| `LOG_FORMAT` | `json` | `json` (one object per line) or `text` |
| `LOG_LEVEL` | `INFO` | Standard level name. `DEBUG` also logs each clip received |
| `WS_MAX_MESSAGE_BYTES` | `5242880` (5 MiB) | Largest single clip |
| `WS_MAX_MEETING_BYTES` | `104857600` (100 MiB) | Total audio accepted per meeting, across all connections, until the server restarts |
| `WS_QUEUE_SIZE` | `8` | Clips waiting between the socket and transcription, per connection |

## Docker Compose

[`docker-compose.yml`](../docker-compose.yml) passes on `SUMMARY_MODE` and `OPENAI_API_KEY`, from your shell or from a `.env` file beside it. It sets the model and the database path itself; edit the file to change those or to add other settings.

The database is kept in the `meeting-data` volume. `docker compose down` keeps it and `docker compose down -v` deletes it. The Whisper model is not in the image or the volume, so it is downloaded again whenever the container is recreated.

## Logs and request ids

Every HTTP response has an `X-Request-ID` header. If the client sends one (up to 128 printable characters, no spaces) it is sent back; otherwise the server makes one. Each log line written while handling that request carries the id.

Each WebSocket connection gets a `session_id`, logged with the `meeting_id` when it connects, when it disconnects, and for each clip at `DEBUG`.

## Metrics

`GET /metrics` returns JSON with the count, p50 and p95 time in milliseconds for each stage, overall and per meeting.

| Stage | What is timed |
| --- | --- |
| `receive` | Checking a clip and waiting for space in the queue. Grows when transcription falls behind |
| `speaker_match` | Voice embedding and matching, including waiting for another clip's turn |
| `transcribe` | Whisper, including waiting for another clip's turn and, on first use, the model download |
| `summarise` | Writing one summary. A stored summary that is returned again is not counted |

It keeps the last 1,000 samples per stage, overall and for the 100 most recently started meetings. Everything resets when the server restarts. The response includes meeting ids, and there is no login.
