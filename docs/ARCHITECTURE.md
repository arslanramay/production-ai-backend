# Architecture

How a request moves through the service, and why the layers sit in this order.

## Layers

| Layer | Files | Responsibility |
|---|---|---|
| Middleware | [app/middleware.py](../app/middleware.py) | Request ID, access log, last-resort error boundary, body size limit |
| Routes | [app/routes/](../app/routes/) | HTTP only: parse, call the service, shape the response, idempotency |
| Dependencies | [app/dependencies.py](../app/dependencies.py) | Auth, then rate limit, then hand the route its services |
| Service | [app/service.py](../app/service.py) | Prompt assembly, token limits, retries, usage records, SSE frames |
| Resilience | [app/providers/resilience.py](../app/providers/resilience.py) | Per-attempt timeout, exponential backoff with full jitter |
| Providers | [app/providers/](../app/providers/) | `FakeProvider` and the OpenAI-compatible HTTP adapter |

Routes never call a provider directly, and providers know nothing about HTTP status codes for clients. It is the same split you would make in Express between a controller and a service.

## Request flow for `POST /v1/chat`

1. **`RequestContextMiddleware`** takes a safe `X-Request-ID` from the client or makes one, stores it in a context variable so every log line carries it, and starts a timer. It wraps everything else, so even a 413 or a crash gets a request ID and a log line.
2. **`BodySizeLimitMiddleware`** rejects a declared `Content-Length` over `MAX_BODY_BYTES` with 413 before routing. For chunked bodies it counts bytes as FastAPI reads them and stops at the limit.
3. **FastAPI** matches the route and reads the body.
4. **`require_caller`** checks `Authorization: Bearer <key>` against the configured keys in constant time (401 on failure), then takes a token from that key's rate-limit bucket (429 with `Retry-After` when empty). Auth runs before the rate limit, so anonymous traffic cannot drain a real key's bucket, and before body validation, so anonymous callers never see validation details.
5. **Pydantic** validates the body: roles limited to `user` and `assistant`, message count and length capped, unknown fields rejected (422).
6. **The route** checks the `Idempotency-Key`, if one was sent. A finished match returns the stored response at once; a running match gets 409; a different body gets 422.
7. **`ChatService`** puts the system prompt from [app/prompts/system.md](../app/prompts/system.md) in its own message ahead of the user's messages, rejects a conversation over `MAX_INPUT_TOKENS` (422), and caps `max_tokens` at `MAX_OUTPUT_TOKENS`.
8. **`call_with_retries`** calls the provider under a per-attempt timeout. Timeouts, 429 and 5xx are retried with exponential backoff and full jitter, up to `PROVIDER_MAX_RETRIES` times. Other errors fail at once.
9. **`record_usage`** logs one `usage_recorded` line: key hash, model, prompt version, token counts, cost, latency, attempts and outcome. Prompt and answer text are never logged. Failures are recorded too, with zero tokens.
10. **The route** stores the response under the idempotency key, or releases the key if anything failed, and returns JSON.
11. **`RequestContextMiddleware`** adds the `x-request-id` header and logs `request_completed` with status and duration.

`POST /v1/chat/stream` follows the same path with two differences: there is no idempotency step, and retries stop once the first chunk has arrived. After that point text has reached the client, so a failure ends the stream with an `error` event rather than a retry that would repeat it.

## Diagram

```mermaid
flowchart TD
    client["Client"] --> ctx["RequestContextMiddleware<br/>request ID, access log, 500 boundary"]
    ctx --> size["BodySizeLimitMiddleware<br/>413 over MAX_BODY_BYTES"]
    size --> deps["require_caller<br/>API key (401), rate limit (429)"]
    deps --> route["Route /v1/chat<br/>validation (422), idempotency (409, 422)"]
    route -- "replay" --> client
    route --> service["ChatService<br/>system prompt, token limits"]
    service --> retry["call_with_retries<br/>timeout, backoff with jitter"]
    retry --> provider["Provider<br/>FakeProvider or OpenAI-compatible"]
    provider --> retry
    service --> usage["usage_recorded log line<br/>tokens, cost, latency"]
    service --> route
```

## Where state lives

| State | Where | Lifetime | For more than one instance |
|---|---|---|---|
| Rate-limit buckets | Process memory, per API key | Until restart | Redis, with an atomic Lua script |
| Idempotency keys | Process memory, per API key | `IDEMPOTENCY_TTL_SECONDS` | Redis `SET NX EX` |
| Usage records | Log lines on stdout | Your log retention | A queue or a table if billing depends on them |

Nothing else is stored. Restarting the process clears the first two, which is acceptable for a single instance and the reason the README lists Redis as the first change for production.

## Errors

Every expected failure is an `AppError` with a status and a stable `code`, rendered by [app/errors.py](../app/errors.py) as `{"detail": {"code", "message"}}`. Validation errors list the location and reason but not the rejected input, since that input can be a user's prompt. Anything unexpected is caught by `RequestContextMiddleware`, logged with its traceback and request ID, and returned as a generic 500.
