"""Pure ASGI middleware.

These are written against raw ASGI rather than Starlette's `BaseHTTPMiddleware`
because that class buffers responses, which would break Server-Sent Events.
"""

import json
import logging
import re
import time
import uuid

from fastapi import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import error_body
from app.logs import request_id_var

logger = logging.getLogger("app.request")

REQUEST_ID_HEADER = "x-request-id"
# A client-supplied ID ends up in log lines; restricting its shape stops log injection.
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


async def _send_json(send: Send, status: int, body: dict[str, object]) -> None:
    # The request ID header is added by RequestContextMiddleware's wrapped `send`.
    payload = json.dumps(body, separators=(",", ":")).encode()  # same compact form as JSONResponse
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


class RequestContextMiddleware:
    """Assigns a request ID, logs one line per request, and is the last-resort error boundary."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = dict(scope["headers"]).get(REQUEST_ID_HEADER.encode(), b"").decode("latin-1")
        request_id = incoming if _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status_code = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                headers = list(message.get("headers", []))
                headers.append((REQUEST_ID_HEADER.encode(), request_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            # Boundary handler: log the real cause with the request ID, answer with a
            # generic 500. Re-raising would only add a second, unstructured traceback.
            logger.exception("unhandled_error", extra={"path": scope["path"]})
            if not response_started:
                await _send_json(
                    send_with_id,
                    500,
                    error_body("internal_error", "Something went wrong on our side."),
                )
        finally:
            logger.info(
                "request_completed",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
            request_id_var.reset(token)


PAYLOAD_TOO_LARGE_MESSAGE = "Request body exceeds the {limit}-byte limit."


class BodySizeLimitMiddleware:
    """Rejects request bodies over `max_bytes` with 413 before they are parsed.

    `Content-Length` is checked up front. A chunked request has no length to trust,
    so bytes are also counted as they arrive; going over raises an HTTPException that
    FastAPI's body reader re-raises and the shared error handler turns into the 413.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        message = PAYLOAD_TOO_LARGE_MESSAGE.format(limit=self.max_bytes)
        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            await _send_json(send, 413, error_body("payload_too_large", message))
            return

        received = 0

        async def counting_receive() -> Message:
            nonlocal received
            incoming = await receive()
            if incoming["type"] == "http.request":
                received += len(incoming.get("body", b""))
                if received > self.max_bytes:
                    raise HTTPException(status_code=413, detail=message)
            return incoming

        await self.app(scope, counting_receive, send)
