from __future__ import annotations

import logging
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import request_id_var

REQUEST_ID_HEADER = "X-Request-ID"
_MAX_ID_LENGTH = 128

logger = logging.getLogger("app.request")


def _clean_request_id(value: str | None) -> str | None:
    """Accept a client id only if it is short, printable and has no spaces."""
    if not value or len(value) > _MAX_ID_LENGTH:
        return None
    if not value.isprintable() or " " in value:
        return None
    return value


class RequestIDMiddleware:
    """Echo X-Request-ID (or generate one) and log each HTTP request.

    Written as plain ASGI so the ContextVar is visible to the route handler and
    so WebSocket scopes pass through untouched (they get a session id instead).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = _clean_request_id(Headers(scope=scope).get(REQUEST_ID_HEADER))
        request_id = incoming or uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            logger.info(
                "%s %s -> %s in %.1f ms",
                scope["method"],
                scope["path"],
                status_code,
                (time.perf_counter() - started) * 1000,
            )
            request_id_var.reset(token)
