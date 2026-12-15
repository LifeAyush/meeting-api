from __future__ import annotations

import asyncio
import io
import json
import logging
import tempfile
import time
import uuid
import wave
from datetime import datetime

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from app.core.config import ws_max_message_bytes, ws_max_meeting_bytes, ws_queue_size
from app.core import metrics
from app.core.logging import meeting_id_var, session_id_var
from app.core.whisper import transcribe_file
from app.crud.transcript import create_transcript
from app.db import session as db_session
from app.schemas.transcript import TranscriptCreate
from app.services.diarization import get_speaker_embeddings, match_speaker

logger = logging.getLogger("app.websocket")

active_connections: dict[str, list[WebSocket]] = {}
speaker_buffers: dict[str, dict[str, list]] = {}


CLOSE_UNSUPPORTED_DATA = 1003  # malformed / non-WAV chunk
CLOSE_POLICY_VIOLATION = 1008  # per-meeting audio limit reached
CLOSE_MESSAGE_TOO_BIG = 1009  # single message over the size limit

meeting_audio_bytes: dict[str, int] = {}


def _new_queue(maxsize: int) -> asyncio.Queue:
    return asyncio.Queue(maxsize=maxsize)


def validate_wav(data: bytes) -> str | None:
    """Return an error string if data is not a readable WAV file, else None."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return "not a WAV file (missing RIFF/WAVE header)"
    try:
        with wave.open(io.BytesIO(data)) as wf:
            if wf.getnframes() == 0:
                return "WAV chunk contains no audio frames"
    except (wave.Error, EOFError) as exc:
        return f"malformed WAV: {exc}"
    return None


async def _process_chunk(meeting_id: str, data: bytes) -> None:
    with metrics.timed(meeting_id, "speaker_match"):
        embedding = get_speaker_embeddings(data)
        matched_speaker = match_speaker(embedding, speaker_buffers[meeting_id])
    with metrics.timed(meeting_id, "transcribe"):
        transcript_text = await transcribe_audio(data)

    db: Session = db_session.SessionLocal()
    try:
        new_transcript = create_transcript(
            db,
            TranscriptCreate(
                meeting_id=meeting_id,
                speaker=matched_speaker,
                text=transcript_text,
                timestamp=datetime.now(),
            ),
        )
        payload = {
            "id": new_transcript.id,
            "meeting_id": meeting_id,
            "speaker": matched_speaker,
            "timestamp": new_transcript.timestamp.isoformat(),
            "text": transcript_text,
        }
    finally:
        db.close()

    await broadcast(meeting_id, payload)


async def _worker(meeting_id: str, queue: asyncio.Queue) -> None:
    while True:
        data = await queue.get()
        if data is None:
            return
        await _process_chunk(meeting_id, data)


async def websocket_endpoint(websocket: WebSocket, meeting_id: str) -> None:
    """WebSocket endpoint for real-time audio transcription and broadcasting.

    Chunks pass through a bounded queue. When transcription falls behind the
    queue fills, the reader blocks on put(), stops reading the socket, and TCP
    flow control pushes back on the client.
    """
    session_id = uuid.uuid4().hex
    session_token = session_id_var.set(session_id)
    meeting_token = meeting_id_var.set(meeting_id)
    await websocket.accept()
    logger.info("websocket connected")

    if meeting_id not in active_connections:
        active_connections[meeting_id] = []
    active_connections[meeting_id].append(websocket)

    if meeting_id not in speaker_buffers:
        speaker_buffers[meeting_id] = {}

    queue = _new_queue(ws_queue_size())
    worker = asyncio.create_task(_worker(meeting_id, queue))

    async def reject(code: int, reason: str) -> None:
        logger.warning("closing websocket: %s (code %d)", reason, code)
        await websocket.close(code=code, reason=reason)

    try:
        while True:
            data = await websocket.receive_bytes()
            received_at = time.perf_counter()
            logger.debug("chunk received: %d bytes", len(data))

            if len(data) > ws_max_message_bytes():
                await reject(CLOSE_MESSAGE_TOO_BIG, "message exceeds WS_MAX_MESSAGE_BYTES")
                break
            error = validate_wav(data)
            if error:
                await reject(CLOSE_UNSUPPORTED_DATA, error)
                break
            total = meeting_audio_bytes.get(meeting_id, 0) + len(data)
            if total > ws_max_meeting_bytes():
                await reject(CLOSE_POLICY_VIOLATION, "meeting audio limit reached")
                break
            meeting_audio_bytes[meeting_id] = total

            # "receive" covers validation plus the wait for queue space, so
            # backpressure shows up here when transcription falls behind.
            await queue.put(data)
            metrics.record(meeting_id, "receive", time.perf_counter() - received_at)

        # Closed by us: let already-accepted chunks finish before returning.
        await queue.put(None)
        await worker
    except WebSocketDisconnect:
        logger.info("websocket disconnected")
        worker.cancel()
    finally:
        connections = active_connections.get(meeting_id, [])
        if websocket in connections:
            connections.remove(websocket)
        if not worker.done():
            worker.cancel()
        session_id_var.reset(session_token)
        meeting_id_var.reset(meeting_token)


async def transcribe_audio(audio_bytes: bytes) -> str:
    """Transcribe audio bytes to text using Whisper."""
    with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
        tmp.write(audio_bytes)
        tmp.flush()
        return await asyncio.to_thread(transcribe_file, tmp.name)


async def broadcast(meeting_id: str, message: dict) -> None:
    """Broadcast a message to all active WebSocket connections for a meeting."""
    for connection in list(active_connections.get(meeting_id, [])):
        try:
            await connection.send_text(json.dumps(message))
        except Exception:  # peer already closed; keep serving the others
            logger.debug("broadcast to closed connection skipped")
