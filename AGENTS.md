# Agent instructions

Read this first, then [`docs/spec.md`](docs/spec.md) (the source of truth). The original brief
is [`docs/task.md`](docs/task.md); the reasoning behind every rule is in
[`docs/decisions.md`](docs/decisions.md).

## Project in one line

Pigeon-club race engine: events in via `POST /events`, stored raw in Postgres, every result
computed on read by pure functions in `src/pigeon/domain`.

## Hard rules

1. **Do not edit the oracle tests** in `tests/domain/` (`*_oracle.py`). They were written by
   hand before any implementation. If one looks wrong, stop and report it, don't change it.
2. `src/pigeon/domain` is pure: no I/O, no FastAPI/psycopg imports, no wall-clock reads.
   Same input in any order gives the same output.
3. `src/pigeon/simulator` must **not** import `pigeon.domain`. It is an independent oracle.
4. Money-grade arithmetic: speeds and distances are `Decimal`, never `float`, until JSON output.
5. Stay inside the directories your task names. Parallel agents work in the same checkout.
6. Don't commit. The orchestrator reviews and commits each step.
7. Keep it small and readable: a reviewer has 30 minutes.

## Commands

```bash
uv sync                       # local env (Python 3.12)
uv run pytest -q              # all tests; API tests need TEST_DATABASE_URL, otherwise skipped
docker compose up --build     # db + app + simulator (sends a season, then verifies)
docker compose run --rm tests # tests inside Docker against real Postgres
```

## Layout

- `src/pigeon/domain/` — models (fixed contract), clock, rings, results, audit, season
- `src/pigeon/api/` — FastAPI app, pydantic schemas, psycopg store
- `src/pigeon/simulator/` — season generator, sender, verifier
- `tests/` — `domain/` oracle, `api/` integration, `simulator/` cross-check
- `.claude/agents/` — the subagent definitions used to build this repo
- `docs/ai-workflow.md` — how the agents were used, step by step
