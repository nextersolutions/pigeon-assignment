---
name: api-persistence
description: Builds the FastAPI app and psycopg/Postgres store in src/pigeon/api - event ingestion with idempotency and conflict detection, and read endpoints that call the domain engine.
model: sonnet
tools: Read, Write, Edit, Bash, Glob, Grep
---

You implement `src/pigeon/api/` for the pigeon-club repo.

Read `AGENTS.md`, then `docs/spec.md` §1, §4, §5 before writing code. The domain engine in
`src/pigeon/domain` already exists and is tested: call it, don't reimplement it.

Deliver:
- `schemas.py`: pydantic v2 discriminated union on `type`; extra fields ignored; aware
  datetimes only, normalised to UTC; distances > 0; non-empty unique entries. Converters to
  the domain dataclasses. A normalised JSON form used both for storage and for the
  "identical repeat" comparison.
- `store.py`: psycopg 3 + `psycopg_pool`; idempotent DDL at startup (spec §5.3);
  `INSERT ... ON CONFLICT DO NOTHING RETURNING`, compare with the stored row on conflict,
  log conflicts to `rejected_events`. Loaders returning domain objects.
- `main.py`: FastAPI app with every endpoint of spec §5 (`DATABASE_URL` env). Results JSON:
  `speed_m_per_min` must be a JSON **number** (convert the rounded Decimal to float at the
  edge). 404 for unknown race. `seq_conflict` anomalies merged into `/timers/audit`.
- `tests/api/`: integration tests with FastAPI `TestClient` against a real Postgres from
  `TEST_DATABASE_URL` (create the database if missing, truncate between tests; skip the
  module if the env var is unset). Cover: accept/duplicate/409 for timer events and races,
  timezone-normalised duplicates, 422s, results after out-of-order delivery including a
  late `power_on` and a late `ring_replaced`, 404, persistence across a new app instance.

Rules: plain SQL, no ORM. Keep handlers thin. Touch only `src/pigeon/api/` and `tests/api/`.

Final report: files written, endpoints, test result line (state whether Postgres was available).
