# Contributing

Issues and pull requests are welcome. This is a reference project, so the bar is clarity: a change should make the code easier to learn from, not just add features.

## Setup

```bash
make install
make test
make lint
```

All three must pass before a pull request is reviewed.

## What a good change looks like

- **Small and focused.** One concern per pull request.
- **Tested both ways.** A new guard (a limit, a check, an error path) gets a test for the allowed case and the rejected case. Before you push, remove the guard and confirm the test fails.
- **No network in tests.** Use the fake provider, the doubles in [tests/doubles.py](tests/doubles.py), or `httpx.MockTransport`.
- **Typed.** `mypy --strict` passes; no new `Any` without a reason.
- **Comments say why.** Leave out comments that repeat what the code does.

## Changing the prompt or the model

Run the evals before and after, and put both results in the pull request:

```bash
make eval
```

If you fix a bad answer, add the case to [evals/golden.jsonl](evals/golden.jsonl) so it stays fixed.

## Commit messages

[Conventional Commits](https://www.conventionalcommits.org/): `feat(rate-limit): add Redis backend`, `fix(stream): close provider on disconnect`.

## Secrets

Never commit a real key, a `.env` file or a log containing one. [.env.example](.env.example) holds placeholders only.
