from __future__ import annotations

import io
import tempfile
import threading
import uuid
import wave

import numpy as np
from resemblyzer import VoiceEncoder, preprocess_wav

_encoder: VoiceEncoder | None = None
_encoder_lock = threading.Lock()


def get_encoder() -> VoiceEncoder:
    global _encoder
    if _encoder is None:
        _encoder = VoiceEncoder()
    return _encoder


def reset_encoder() -> None:
    global _encoder
    _encoder = None


def _wav_bytes_to_array(audio_bytes: bytes) -> tuple[np.ndarray, int]:
    """Decode PCM WAV bytes to float32 mono samples and sample rate."""
    with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
        sample_rate = wf.getframerate()
        channels = wf.getnchannels()
        sample_width = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())

    if sample_width == 2:
        audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif sample_width == 3:
        # No 24-bit numpy type: put each sample in the top 3 bytes of an int32.
        padded = np.zeros((len(frames) // 3, 4), dtype=np.uint8)
        padded[:, 1:] = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 3)
        audio = padded.view("<i4").ravel().astype(np.float32) / 2147483648.0
    elif sample_width == 4:
        audio = np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        audio = np.frombuffer(frames, dtype=np.uint8).astype(np.float32)
        audio = (audio - 128.0) / 128.0

    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return audio, sample_rate


def get_speaker_embeddings(audio_bytes: bytes) -> np.ndarray:
    """Extract a speaker embedding from raw WAV bytes."""
    try:
        audio, sample_rate = _wav_bytes_to_array(audio_bytes)
        wav = preprocess_wav(audio, sample_rate)
    except Exception:
        # Fallback: write bytes and let Resemblyzer load the path (handles more formats).
        with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
            tmp.write(audio_bytes)
            tmp.flush()
            wav = preprocess_wav(tmp.name)
    with _encoder_lock:
        return get_encoder().embed_utterance(wav)


def match_speaker(
    embedding: np.ndarray,
    speakers: dict[str, tuple[np.ndarray, int]],
    threshold: float = 0.75,
) -> str:
    """Return the closest known speaker id, or allocate a new one.

    Each speaker is kept as (sum of embeddings, count), so memory does not grow
    with the length of the meeting.
    """
    best_id, best_sim = None, threshold
    for speaker_id, (total, count) in speakers.items():
        sim = float(np.inner(embedding, total / count))
        if sim > best_sim:
            best_id, best_sim = speaker_id, sim

    if best_id is None:
        speaker_id = str(uuid.uuid4())[:8]
        speakers[speaker_id] = (embedding, 1)
        return speaker_id

    total, count = speakers[best_id]
    speakers[best_id] = (total + embedding, count + 1)
    return best_id
