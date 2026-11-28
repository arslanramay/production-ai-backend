# Production AI Backend: a FastAPI Reference Service for LLM APIs

A small FastAPI service that puts an LLM behind an HTTP API the way you would in production: API keys, rate limits, idempotent retries, timeouts, backoff, request IDs, JSON logs, usage and cost records, and an eval harness next to the code.

It runs with no API keys and no network. The default provider is a deterministic fake, so you can clone it, run it and read the tests in a few minutes. Point it at Ollama or any OpenAI-compatible server when you want a real model.

It is a reference, not a framework. Each production concern is one short file with its own tests, so you can lift the parts you need into your own service. It is for Python developers who want to see how to put an LLM behind a FastAPI API.

## Contents

- [Quick start](#quick-start)
- [Endpoints](#endpoints)
- [Production concerns and where they live](#production-concerns-and-where-they-live)
- [Using a real model](#using-a-real-model)
- [Evals](#evals)
- [Tests and checks](#tests-and-checks)
- [Docker](#docker)
- [What is deliberately not here](#what-is-deliberately-not-here)
- [Running it on AWS](#running-it-on-aws)
- [Roadmap](#roadmap)
- [FAQ](#faq)
- [Related repositories](#related-repositories)
- [License](#license)

## Quick start

You need Python 3.12 or newer and `make`. From a clone of this repository:

```bash
make install            # creates .venv and installs the package with dev tools
cp .env.example .env    # sets API_KEYS=local-dev-key and the fake provider
make run                # serves on http://localhost:8000
```

Then, in another terminal:

```bash
curl -s localhost:8000/healthz
```

```json
{"status":"ok"}
```

Interactive API docs are at `http://localhost:8000/docs`. Every setting is listed, with its default, in [.env.example](.env.example) and [app/config.py](app/config.py).

## Endpoints

| Method and path | Auth | What it does |
|---|---|---|
| `GET /healthz` | none | Liveness. The process is up; nothing else is checked. |
| `GET /readyz` | none | Readiness. Answers 503 when the provider is unreachable. |
| `POST /v1/chat` | API key | One JSON answer. Accepts an `Idempotency-Key` header. |
| `POST /v1/chat/stream` | API key | The answer as Server-Sent Events. |

The examples below were run against the fake provider. IDs and request IDs are random, so yours will differ.

### Chat

```bash
curl -s localhost:8000/v1/chat \
  -H "Authorization: Bearer local-dev-key" \
  -H "Content-Type: application/json" \
  -d '{"messages": [{"role": "user", "content": "What is the capital of France?"}]}'
```

```json
{"id":"chat_f672c07cee3f414e993e06e0d106d83a","model":"fake-1","content":"The capital of France is Paris.","finish_reason":"stop","usage":{"prompt_tokens":74,"completion_tokens":8,"total_tokens":82,"estimated":true,"cost_usd":"0.000000"}}
```

`prompt_tokens` includes the service's system prompt. `estimated` is `true` because the fake provider does not report usage, so the service counts tokens itself (about four characters per token). `cost_usd` is zero until you set prices.

Messages may only have the roles `user` and `assistant`. The system prompt lives in [app/prompts/system.md](app/prompts/system.md) and belongs to the service, so a client cannot replace it.

### Streaming

```bash
curl -sN localhost:8000/v1/chat/stream \
  -H "Authorization: Bearer local-dev-key" \
  -H "Content-Type: application/json" \
  -d '{"messages": [{"role": "user", "content": "What is the capital of France?"}]}'
```

```text
event: token
data: {"text": "The"}

event: token
data: {"text": " capital"}

event: token
data: {"text": " of"}

event: token
data: {"text": " France"}

event: token
data: {"text": " is"}

event: token
data: {"text": " Paris."}

event: done
data: {"id": "chat_350bae6a371f47ca8d3f72e57427ead1", "model": "fake-1", "usage": {"prompt_tokens": 74, "completion_tokens": 8, "total_tokens": 82, "estimated": true, "cost_usd": "0.000000"}}
```

If the provider fails before the first token, you get a normal JSON error with a 5xx status. If it fails after tokens have been sent, the stream ends with an `event: error` frame instead of `done`, because the status line has already gone out. Set `FAKE_TOKEN_DELAY_SECONDS=0.05` to watch the tokens arrive one by one.

### Idempotent retries

Send the same `Idempotency-Key` twice and the second call returns the stored response without calling the model again:

```bash
curl -si localhost:8000/v1/chat \
  -H "Authorization: Bearer local-dev-key" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: order-123" \
  -d '{"messages": [{"role": "user", "content": "Why use an idempotency key?"}]}'
```

The first call returns `200` with a new `id`. Repeat it and the response has the same `id` and body, plus this header:

```text
idempotent-replayed: true
```

The same key with a different body gets `422 idempotency_key_reused`. A failed request releases its key so the retry runs for real.

### Errors

Every error has the same shape, and every response carries an `x-request-id` header that matches the server's log lines.

```bash
curl -s localhost:8000/v1/chat \
  -H "Content-Type: application/json" \
  -d '{"messages": [{"role": "user", "content": "hi"}]}'
```

```json
{"detail":{"code":"unauthorized","message":"Send your API key as 'Authorization: Bearer <key>'."}}
```

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_idempotency_key` | The key is empty, too long or not printable |
| 401 | `unauthorized` | Missing or unknown API key |
| 409 | `idempotency_in_progress` | The first request with this key is still running |
| 413 | `payload_too_large` | Body over `MAX_BODY_BYTES` |
| 422 | `validation_error` | Body fails validation (your input is not echoed back) |
| 422 | `input_too_long` | Conversation over `MAX_INPUT_TOKENS` |
| 422 | `idempotency_key_reused` | Same key, different body |
| 429 | `rate_limited` | Bucket empty; wait `Retry-After` seconds |
| 500 | `internal_error` | A bug. The traceback is in the log, never in the response |
| 502 | `provider_error` | The provider rejected the request (not retried) |
| 503 | `provider_unavailable` | The provider kept failing after retries |
| 504 | `provider_timeout` | The provider did not answer in time |

## Production concerns and where they live

| Concern | File | Notes |
|---|---|---|
| Settings from the environment | [app/config.py](app/config.py) | pydantic-settings; secrets typed as `SecretStr` so they don't print |
| API-key auth, constant-time compare | [app/security.py](app/security.py) | `hmac.compare_digest` over SHA-256 digests; logs a short key hash, never the key |
| Per-key rate limiting | [app/rate_limit.py](app/rate_limit.py) | In-memory token bucket. The docstring explains the Redis version |
| Idempotency keys | [app/idempotency.py](app/idempotency.py), [app/routes/chat.py](app/routes/chat.py) | Scoped per API key, with a TTL |
| Request IDs | [app/middleware.py](app/middleware.py) | Accepts a safe incoming `X-Request-ID` or makes one |
| Structured JSON logging | [app/logs.py](app/logs.py) | One JSON object per line, request ID on every line |
| Timeouts, retries, backoff with jitter | [app/providers/resilience.py](app/providers/resilience.py) | Per-attempt timeout; retries only on timeouts, 429 and 5xx |
| Request size limit | [app/middleware.py](app/middleware.py) | Checks `Content-Length` and counts chunked bodies |
| Input and output token limits | [app/service.py](app/service.py) | Rejects long conversations; caps `max_tokens` |
| Token and cost record per request | [app/usage.py](app/usage.py) | Exact decimals; logged as `usage_recorded` |
| Graceful errors | [app/errors.py](app/errors.py), [app/middleware.py](app/middleware.py) | One error shape; no stack traces to clients |
| Streaming that fails cleanly | [app/service.py](app/service.py) | Retries before the first token only |
| Versioned prompt | [app/prompts/system.md](app/prompts/system.md) | The prompt's content hash is logged with each usage record |
| Health and readiness | [app/routes/health.py](app/routes/health.py) | Liveness never depends on the provider |

The request flow, step by step, is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Using a real model

[app/providers/openai_compat.py](app/providers/openai_compat.py) talks to any server with an OpenAI-style `/chat/completions` endpoint: Ollama, vLLM, LM Studio, LiteLLM or OpenAI itself. For a local Ollama, set these in `.env`:

```bash
PROVIDER=openai_compat
OPENAI_BASE_URL=http://localhost:11434/v1
MODEL=<a pinned tag you have pulled, e.g. name:size, never "latest">
```

Then set `PRICE_INPUT_PER_1K_USD` and `PRICE_OUTPUT_PER_1K_USD` if the model costs money, from the provider's current price page.

> [!NOTE]
> The adapter's tests use `httpx.MockTransport`, so they pin the request it sends and how it reads replies, but they never talk to a real server. Before relying on it, run `make run` with the settings above, hit `/readyz`, and send one chat and one stream request.

## Evals

[evals/golden.jsonl](evals/golden.jsonl) holds a small set of prompts with deterministic checks: words the answer must contain, words it must not contain, and a length limit. [evals/run.py](evals/run.py) sends each prompt through the real `ChatService` (same system prompt, limits and retries as the API) and scores the answers.

```bash
make eval                                    # the configured provider; fake by default
.venv/bin/python -m evals.run --min-pass-rate 0.8
```

The runner exits non-zero below the pass rate, so it can gate CI. [tests/test_evals.py](tests/test_evals.py) runs it against the fake provider on every `make test`.

Why evals sit next to the service rather than in a separate repo:

- A prompt, model or temperature change is a code change. The eval that judges it should change in the same pull request.
- The runner calls the same service code the API does. An eval that builds its own prompt measures a different system from the one you ship.
- A production bug becomes a new line in `golden.jsonl`, the same way a backend bug becomes a regression test.

With the fake provider the score only proves the harness works. The numbers mean something once you point it at a real model.

## Tests and checks

```bash
make test    # pytest with coverage; fails under the floor set in pyproject.toml
make lint    # ruff check, ruff format --check, mypy --strict
```

Tests use httpx against the app in-process. They need no network, no keys and no running server. Each production concern above has tests for both the happy path and the guard.

## Docker

```bash
make docker-build
docker run --rm -p 8000:8000 -e API_KEYS=local-dev-key production-ai-backend:local
```

Or `docker compose up --build`. The image is multi-stage, based on `python:3.13-slim`, runs as a non-root user, and has a `HEALTHCHECK` on `/healthz`. The Dockerfile and compose file have not been built or run yet; treat them as a starting point and report anything that breaks. In compose, `OPENAI_BASE_URL` defaults to `host.docker.internal`, so the container can reach Ollama running on your machine.

## What is deliberately not here

- **A database.** Usage goes to logs, and idempotency and rate-limit state live in memory. That is correct for one process and wrong for several.
- **Multi-instance state.** Run more than one replica and each keeps its own rate-limit buckets and idempotency keys. Move both to Redis first; the docstrings in [app/rate_limit.py](app/rate_limit.py) and [app/idempotency.py](app/idempotency.py) say how.
- **User accounts, roles or OAuth.** API keys only. There is no 403 path because there are no roles.
- **A vendor SDK or LLM framework.** Plain httpx keeps the adapter small and testable.
- **Response caching, RAG and tool calling.** They are separate topics and would hide the basics.
- **Tracing and metrics.** Logs carry request IDs and latency; add OpenTelemetry when you have somewhere to send it.
- **Model-graded evals.** Only deterministic checks so far.

## Running it on AWS

Nothing here is AWS-specific, which is the point: the same container runs anywhere. These are the pieces you would add.

| Need | AWS service | Change in this repo |
|---|---|---|
| Run the container | ECS on Fargate behind an Application Load Balancer | None. Point the container and target-group health checks at `/healthz`. `/readyz` checks the provider, so wiring it to the load balancer would pull every instance when the provider has an outage |
| Or run without servers | Lambda with the [Lambda Web Adapter](https://github.com/aws/aws-lambda-web-adapter) | Streaming needs Lambda response streaming; in-memory limits reset on every cold start, so use Redis |
| Keep API keys and provider keys secret | Secrets Manager | Inject them as `API_KEYS` and `OPENAI_API_KEY` through the ECS task definition's `secrets` |
| Share rate limits and idempotency keys | ElastiCache (Redis or Valkey) | Swap the two in-memory stores, as their docstrings describe |
| Logs, cost per key, alarms | CloudWatch Logs and Logs Insights | None. Logs Insights discovers fields in JSON lines, so you can filter on `key_id`, `outcome` or `request_id` straight away |
| Managed models | Amazon Bedrock | Add a provider next to `openai_compat.py` that implements the same four methods |

## Roadmap

- A NestJS version of the same service, with the same endpoints, error codes and test cases. Planned, not built.
- A Redis-backed rate limiter and idempotency store behind the existing interfaces.
- Model-graded eval checks with a written rubric.

## FAQ

### How do I stream LLM responses from FastAPI?

`POST /v1/chat/stream` returns the answer as Server-Sent Events: one `token` event per piece of text, then a `done` event with the usage record. If the provider fails after tokens have been sent, the stream ends with an `event: error` frame instead of `done`. See [Streaming](#streaming) for a full example and [app/service.py](app/service.py) for the code.

### How do idempotency keys stop duplicate LLM calls on retry?

Send an `Idempotency-Key` header. The first call runs the model and the service stores the response. A retry with the same key gets the stored response back, with the header `idempotent-replayed: true`, and the model is not called again. Keys are scoped per API key and expire after a TTL. See [Idempotent retries](#idempotent-retries).

### Can I run it with a local model instead of OpenAI?

Yes. Set `PROVIDER=openai_compat` and point `OPENAI_BASE_URL` at Ollama, vLLM, LM Studio, LiteLLM or any server with an OpenAI-style `/chat/completions` endpoint. With no settings at all it uses a deterministic fake provider, so it runs with no API keys and no network. See [Using a real model](#using-a-real-model).

### How does it limit requests per API key?

Each API key gets its own in-memory token bucket. When the bucket is empty the service answers `429 rate_limited` with a `Retry-After` header. The state lives in memory, so run it as one process or move the bucket to Redis first. See [app/rate_limit.py](app/rate_limit.py).

## Related repositories

- [llm-evals-and-guardrails-guide](https://github.com/arslanramay/llm-evals-and-guardrails-guide) — go here for evals beyond the deterministic checks in this repo, and for defences against prompt injection
- [rag-pipeline-cookbook](https://github.com/arslanramay/rag-pipeline-cookbook) — go here to add retrieval to a service like this one
- [mcp-server-cookbook](https://github.com/arslanramay/mcp-server-cookbook) — go here to expose tools to AI clients over the Model Context Protocol
- [ai-agent-frameworks-compared](https://github.com/arslanramay/ai-agent-frameworks-compared) — go here when you need an agent loop and tool calling, which this repo leaves out
- [awesome-aws-ai-engineering](https://github.com/arslanramay/awesome-aws-ai-engineering) — go here for AWS options for running and hosting a service like this
- [ai-engineering-toolkit](https://github.com/arslanramay/ai-engineering-toolkit) — go here for a wider list of tools for building LLM apps

## License

[MIT](LICENSE)
