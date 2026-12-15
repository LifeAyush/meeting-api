"""Structured logging with per-request / per-session context.

Context ids live in ContextVars so every log line emitted while handling a
request (or a WebSocket session) carries the same request_id / session_id and
meeting_id without passing them around by hand.
"""
from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from datetime import datetime, timezone

from app.core.config import log_format, log_level

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
session_id_var: ContextVar[str | None] = ContextVar("session_id", default=None)
meeting_id_var: ContextVar[str | None] = ContextVar("meeting_id", default=None)

_TEXT_FORMAT = "%(asctime)s %(levelname)s %(name)s [%(context)s] %(message)s"


def _install_record_factory() -> None:
    """Stamp the context ids on every LogRecord, whichever handler sees it."""
    previous = logging.getLogRecordFactory()
    if getattr(previous, "_meeting_api", False):
        return

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        record.request_id = request_id_var.get()
        record.session_id = session_id_var.get()
        record.meeting_id = meeting_id_var.get()
        parts = [
            f"{key}={value}"
            for key, value in (
                ("request_id", record.request_id),
                ("session_id", record.session_id),
                ("meeting_id", record.meeting_id),
            )
            if value
        ]
        record.context = " ".join(parts) or "-"
        return record

    factory._meeting_api = True  # type: ignore[attr-defined]
    logging.setLogRecordFactory(factory)


class JsonFormatter(logging.Formatter):
    """One JSON object per line; unset ids are omitted."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("request_id", "session_id", "meeting_id"):
            value = getattr(record, key, None)
            if value:
                payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging() -> None:
    """Install a single stderr handler on the root logger (idempotent)."""
    handler = logging.StreamHandler()
    _install_record_factory()
    handler.set_name("meeting-api")
    if log_format() == "text":
        handler.setFormatter(logging.Formatter(_TEXT_FORMAT))
    else:
        handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    for existing in list(root.handlers):
        if existing.get_name() == "meeting-api":
            root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(log_level())
