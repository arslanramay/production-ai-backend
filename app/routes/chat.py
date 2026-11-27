"""Chat endpoints. Thin on purpose: the work happens in `ChatService`."""

from typing import Annotated, Any

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse, StreamingResponse

from app.dependencies import CallerDep, ServicesDep
from app.idempotency import fingerprint
from app.schemas import ChatRequest, ChatResponse

router = APIRouter(prefix="/v1", tags=["chat"])

_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"description": "Missing or invalid API key"},
    413: {"description": "Request body too large"},
    422: {"description": "Invalid body, input too long, or idempotency key reused"},
    429: {"description": "Rate limited; see Retry-After"},
    502: {"description": "Provider rejected the request"},
    503: {"description": "Provider unavailable after retries"},
    504: {"description": "Provider timed out"},
}


@router.post(
    "/chat",
    response_model=ChatResponse,
    responses={**_ERROR_RESPONSES, 409: {"description": "Same Idempotency-Key still running"}},
)
async def chat(
    body: ChatRequest,
    caller: CallerDep,
    services: ServicesDep,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Answer a conversation in a single JSON response.

    Send an `Idempotency-Key` header to make retries safe: a repeat with the same key
    and body returns the stored response without calling the model again.
    """
    if idempotency_key is None:
        response = await services.chat.complete(body, caller)
        return JSONResponse(response.model_dump())

    store = services.idempotency
    stored = store.begin(
        caller.key_id, idempotency_key, fingerprint(body.model_dump_json().encode())
    )
    if stored is not None:
        return JSONResponse(stored, headers={"Idempotent-Replayed": "true"})

    completed = False
    try:
        payload = (await services.chat.complete(body, caller)).model_dump()
        store.complete(caller.key_id, idempotency_key, payload)
        completed = True
    finally:
        # Any failure, including a client disconnect, frees the key so a retry runs.
        if not completed:
            store.release(caller.key_id, idempotency_key)
    return JSONResponse(payload)


@router.post(
    "/chat/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}, **_ERROR_RESPONSES},
)
async def chat_stream(
    body: ChatRequest, caller: CallerDep, services: ServicesDep
) -> StreamingResponse:
    """Stream the answer as Server-Sent Events.

    Events: `token` (`{"text": ...}`) for each piece of text, then `done` with the
    usage record, or `error` (`{"code", "message"}`) if the provider fails mid-stream.
    """
    events = await services.chat.open_stream(body, caller)
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        # no-transform and X-Accel-Buffering stop proxies such as nginx from buffering
        # the stream into one late response.
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
