import os


def whisper_model_name() -> str:
    return os.getenv("WHISPER_MODEL", "tiny")


def summary_mode() -> str:
    """mock | openai"""
    return os.getenv("SUMMARY_MODE", "mock").strip().lower()


def openai_api_key() -> str | None:
    return os.getenv("OPENAI_API_KEY")


def log_format() -> str:
    """json | text"""
    value = os.getenv("LOG_FORMAT", "json").strip().lower()
    return value if value in {"json", "text"} else "json"


def log_level() -> str:
    return os.getenv("LOG_LEVEL", "INFO").strip().upper()


def cors_allow_origins() -> list[str]:
    """Browser origins allowed to call the API (comma separated, default none)."""
    return [o.strip() for o in os.getenv("CORS_ALLOW_ORIGINS", "").split(",") if o.strip()]


def _int_env(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def ws_max_message_bytes() -> int:
    """Largest single WebSocket audio message accepted (default 5 MiB)."""
    return _int_env("WS_MAX_MESSAGE_BYTES", 5 * 1024 * 1024)


def ws_max_meeting_bytes() -> int:
    """Total audio accepted per meeting across all messages (default 100 MiB)."""
    return _int_env("WS_MAX_MEETING_BYTES", 100 * 1024 * 1024)


def ws_queue_size() -> int:
    """Chunks buffered between the socket reader and transcription (default 8)."""
    return _int_env("WS_QUEUE_SIZE", 8)
