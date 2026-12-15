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
