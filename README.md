# Meeting API

Meeting API is a small FastAPI server that turns short clips of meeting audio into text, with a speaker label on each clip. It can also write a summary with action items.

Clips arrive over a WebSocket while the meeting is going on. [Whisper](https://github.com/openai/whisper) transcribes them and [Resemblyzer](https://github.com/resemble-ai/Resemblyzer) compares voices. Both run on your machine, and neither needs a GPU.

Know these three things first:

- **Speaker labels are approximate.** Each clip gets one label, a random id such as `f989c42a`, never a name. Similar voices can share a label.
- **The summary is a placeholder by default.** It repeats the start of the transcript and returns one fixed action item. Real summaries need an OpenAI key, and the transcript is sent to OpenAI.
- **There is no login.** Run it on your own machine, not on the public internet.

## Try it

You need Docker, and a short WAV recording of someone speaking, saved as `clip.wav` (5 MB at most). This builds the image, which is about 3 GB, and starts the server:

```bash
git clone https://github.com/LifeAyush/meeting-api
cd meeting-api
docker compose up --build -d --wait
```

Put `clip.wav` in this folder, copy it in, and run the demo on it. The first clip is slower, because Whisper downloads its `tiny` model (about 76 MB):

```bash
docker compose cp clip.wav api:/tmp/clip.wav
docker compose exec api python scripts/demo.py --wav /tmp/clip.wav
```

The demo creates a meeting, sends the clip, and asks for a summary. This is part of the output for a five second computer-generated voice:

```text
ws_payload= {
  "id": 2,
  "meeting_id": "cce1cd7a-e75f-4d65-a4a6-8d8899c297fd",
  "speaker": "57f9c74f",
  "timestamp": "2026-12-16T16:53:56.284440",
  "text": "Good morning everyone! Let us begin with the budget for the next quarter and the hiring plan."
}
```

No recording to hand? Leave out `--wav` and the demo sends a one second tone. That checks that everything runs, but the transcript will be empty.

Run `docker compose down` when you are done, or `docker compose down -v` to delete the stored transcripts too.

### Without Docker

You need Python 3.11, [ffmpeg](https://ffmpeg.org/) and a C compiler.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --env-file .env
```

Then, in a second terminal:

```bash
source .venv/bin/activate
python scripts/demo.py --wav clip.wav
```

## How it works

```mermaid
flowchart LR
    client[Client] -->|WAV clips| check[Check the clip]
    check --> queue[Short queue]
    queue --> voice[Compare voices]
    voice --> whisper[Transcribe with Whisper]
    whisper --> db[(SQLite)]
    whisper -->|text and speaker label| client
    db --> summary[Summary on request]
```

1. The client opens a WebSocket for a meeting and sends clips. Each one must be a complete WAV file.
2. Clips wait in a short queue. When it is full, the server stops reading, so a fast client slows down and no audio is dropped.
3. The voice in the clip is compared with the voices already heard in that meeting. The closest match above a threshold gets the label; otherwise the clip gets a new one.
4. Whisper transcribes the clip. The text is stored and sent to everyone connected to the meeting.
5. A summary is written when one is asked for, from the text stored so far.

## What testing showed

The automated tests replace the models with stand-ins, and they passed. Running the server with the real Whisper and Resemblyzer code showed problems they had missed.

### Meetings hung when several ran at once

With four meetings sending audio together, one got its transcript. The other three waited 90 seconds with no reply, and nothing was logged.

All meetings share one Whisper model, and Whisper attaches temporary hooks to it while it works. Two clips at once interfered with each other. The error then ended that meeting's worker without a message. Now Whisper takes one clip at a time, and a clip that fails is logged and reported to its sender while the next one carries on. The same check gets four replies out of four.

### Audio was lost when a client disconnected

A client sent three clips and closed the connection normally. None were stored.

The server cancelled its remaining work as soon as the client left. Now it finishes every clip it has accepted, and the same check stores all three.

### A summary could be stuck on an empty meeting

Asking for a summary before any audio arrived stored "No transcript content was available". Every later request returned that same text, however much was said afterwards.

Now a stored summary is reused only until the meeting has newer text.

The first two fixes are in [e23efb4](https://github.com/LifeAyush/meeting-api/commit/e23efb4) and the third is in [772bad4](https://github.com/LifeAyush/meeting-api/commit/772bad4).

## Limits

- **Clips, not a continuous stream.** Each clip is transcribed on its own, so a word cut in half between two clips can be lost.
- **One speaker per clip.** If two people talk in a clip, it still gets one label. A very short clip can get a new label for someone already heard.
- **Accuracy has not been measured on real meetings.** Only computer-generated voices have been tried, and two similar ones were given the same label.
- **Real OpenAI summaries are untested.** The code has only been run against a canned reply.
- **Transcripts are stored as plain text** in SQLite, and there is no way to delete one through the API. Audio is kept only while it is being processed.
- **Anyone who can reach the port can use it**, and `GET /metrics` lists recent meeting ids.
- **Run one server process.** Voices and audio totals are kept in memory, so after a restart the same person gets a new label.

## More detail

- [API](docs/api.md): routes, message format, close codes and size limits
- [Configuration](docs/configuration.md): every setting, logs and metrics

## Tests and code

```bash
pytest -q
```

The tests do not download or run the models, so they say nothing about accuracy. To read the code, start with [`app/api/v1/websocket.py`](app/api/v1/websocket.py), then [`app/services/diarization.py`](app/services/diarization.py) and [`app/services/summarizer.py`](app/services/summarizer.py).

The first WebSocket test client, in [`testing`](testing), came from AniketMonty.

Questions about this project? [Book 30 minutes](https://cal.com/ayush-patil-s2zg3v/30min).

## License

[MIT](LICENSE)
