from __future__ import annotations

import asyncio
import io
import json
import logging
import tempfile
import time
import uuid
import wave
from datetime import datetime, timezone

from fastapi import WebSocket
from sqlalchemy.orm import Session

from app.core.config import ws_max_message_bytes, ws_max_meeting_bytes, ws_queue_size
from app.core import metrics
from app.core.logging import meeting_id_var, session_id_var
from app.core.whisper import transcribe_file
from app.crud.meeting import get_meeting
from app.crud.transcript import create_transcript
from app.db import session as db_session
from app.schemas.transcript import TranscriptCreate
from app.services.diarization import get_speaker_embeddings, match_speaker

logger = logging.getLogger("app.websocket")

active_connections: dict[str, list[WebSocket]] = {}
speaker_buffers: dict[str, dict[str, tuple]] = {}


CLOSE_UNSUPPORTED_DATA = 1003  # text message, or malformed / non-WAV chunk
CLOSE_POLICY_VIOLATION = 1008  # unknown meeting, or per-meeting audio limit reached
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
            # Read a frame: the header can promise audio that is not there.
            if not wf.readframes(1):
                return "WAV chunk contains no audio frames"
    except (wave.Error, EOFError) as exc:
        return f"malformed WAV: {exc}"
    return None


def _meeting_exists(meeting_id: str) -> bool:
    db: Session = db_session.SessionLocal()
    try:
        return get_meeting(db, meeting_id) is not None
    finally:
        db.close()


def _store_transcript(meeting_id: str, speaker: str, text: str) -> dict:
    db: Session = db_session.SessionLocal()
    try:
        row = create_transcript(
            db,
            TranscriptCreate(
                meeting_id=meeting_id,
                speaker=speaker,
                text=text,
                timestamp=datetime.now(timezone.utc).replace(tzinfo=None),
            ),
        )
        return {
            "id": row.id,
            "meeting_id": meeting_id,
            "speaker": speaker,
            "timestamp": row.timestamp.isoformat(),
            "text": text,
        }
    finally:
        db.close()


async def _process_chunk(meeting_id: str, data: bytes) -> None:
    # Model and database calls block, so they all run in worker threads.
    with metrics.timed(meeting_id, "speaker_match"):
        embedding = await asyncio.to_thread(get_speaker_embeddings, data)
        speaker = match_speaker(embedding, speaker_buffers[meeting_id])
    with metrics.timed(meeting_id, "transcribe"):
        text = await transcribe_audio(data)
    payload = await asyncio.to_thread(_store_transcript, meeting_id, speaker, text)
    await broadcast(meeting_id, payload)


async def _worker(websocket: WebSocket, meeting_id: str, queue: asyncio.Queue) -> None:
    while True:
        data = await queue.get()
        if data is None:
            return
        try:
            await _process_chunk(meeting_id, data)
        except Exception:
            # One bad chunk must not stop the ones behind it.
            logger.exception("chunk could not be processed")
            await _send(
                websocket, {"meeting_id": meeting_id, "error": "chunk could not be processed"}
            )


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

    async def reject(code: int, reason: str) -> None:
        logger.warning("closing websocket: %s (code %d)", reason, code)
        await websocket.close(code=code, reason=reason)

    if not await asyncio.to_thread(_meeting_exists, meeting_id):
        await reject(CLOSE_POLICY_VIOLATION, "unknown meeting")
        session_id_var.reset(session_token)
        meeting_id_var.reset(meeting_token)
        return

    active_connections.setdefault(meeting_id, []).append(websocket)
    speaker_buffers.setdefault(meeting_id, {})
    queue = _new_queue(ws_queue_size())
    worker = asyncio.create_task(_worker(websocket, meeting_id, queue))

    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                logger.info("websocket disconnected")
                _forget_connection(meeting_id, websocket)
                break
            data = message.get("bytes")
            if data is None:
                await reject(CLOSE_UNSUPPORTED_DATA, "expected binary WAV data, got text")
                break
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

        # Whoever closed, finish the chunks that were already accepted.
        await queue.put(None)
        await worker
    finally:
        _forget_connection(meeting_id, websocket)
        if not worker.done():
            worker.cancel()
        session_id_var.reset(session_token)
        meeting_id_var.reset(meeting_token)


def _forget_connection(meeting_id: str, websocket: WebSocket) -> None:
    connections = active_connections.get(meeting_id, [])
    if websocket in connections:
        connections.remove(websocket)
    if not connections:
        active_connections.pop(meeting_id, None)


async def transcribe_audio(audio_bytes: bytes) -> str:
    """Transcribe audio bytes to text using Whisper."""
    with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
        tmp.write(audio_bytes)
        tmp.flush()
        return await asyncio.to_thread(transcribe_file, tmp.name)


async def broadcast(meeting_id: str, message: dict) -> None:
    """Broadcast a message to all active WebSocket connections for a meeting."""
    for connection in list(active_connections.get(meeting_id, [])):
        await _send(connection, message)


async def _send(websocket: WebSocket, message: dict) -> None:
    try:
        await websocket.send_text(json.dumps(message))
    except Exception:  # peer already closed; keep serving the others
        logger.debug("message to closed connection skipped")
