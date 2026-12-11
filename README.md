# Pigeon Club: season race engine

This app receives timer, club and owner events, stores them in PostgreSQL, and returns race
results per the club's protocol. It corrects timer clocks after power cuts and tolerates
duplicates, any arrival order and late ring replacements. It also settles three of the
club's disputes: why a bird is missing or slow, which loft's timer looks suspicious, and
which bird is most reliable.

- Brief: [`docs/task.md`](docs/task.md)
- Rules as implemented: [`docs/spec.md`](docs/spec.md)
- Every assumption and why: [`docs/decisions.md`](docs/decisions.md)
- How AI agents built it: [`docs/ai-workflow.md`](docs/ai-workflow.md)

## Run it (only Docker needed)

```bash
docker compose up --build
```

This starts three services:
- **db**: Postgres 16, with data in the `pgdata` volume.
- **app**: the API on <http://localhost:8000>, with Swagger UI at <http://localhost:8000/docs>.
- **simulator**: generates a seeded season of 6 races, posts it with chaos (shuffled order,
  bursts, duplicates, power cuts, late or missing clock checks and ring swaps), then checks
  every race's `/results` against its own ground truth. It prints `6 races, … expected results: OK`, or a diff.

Data survives `docker compose down` followed by `up`. Only `down -v` wipes it. All images are
official, free and multi-arch (amd64 and arm64). The whole stack and test suite were run on
amd64 natively and on `linux/arm64` under emulation (`DOCKER_DEFAULT_PLATFORM=linux/arm64`).

## Check everything in one go

```bash
./scripts/verify.sh
```

The script:
1. Builds the image.
2. Runs the test suite inside Docker against real Postgres. On its own, that step is
   `docker compose run --rm tests`.
3. Runs the simulator twice. The second run must be a no-op.
4. Runs `down` then `up`, and verifies the results survived.

## Use it

```bash
curl -X POST localhost:8000/events -H 'content-type: application/json' -d '{"type":"race","race_id":"R1","release_at":"2026-06-01T06:00:00Z","entries":[{"ring":"UA-26-0001","loft_id":"L1"}],"distances_m":{"L1":120000}}'
curl -X POST localhost:8000/events -H 'content-type: application/json' -d '{"type":"arrival","timer_id":"T1","seq":1,"race_id":"R1","ring":"UA-26-0001","clock":"2026-06-01T07:40:00Z"}'
curl localhost:8000/races/R1/results    # [{"ring":"UA-26-0001","speed_m_per_min":1200.0}]
```

| Endpoint | What it answers |
|---|---|
| `POST /events` | Takes one event. Responses: `200 accepted`, `200 duplicate` for an identical retry, `409` when the same key arrives with a different payload, `422` for an invalid event. |
| `GET /races/{id}/results` | Race results per the protocol, fastest first. |
| `GET /races/{id}/report` | Every entered bird: `timed`, `pending_clock_check`, `not_arrived`, `ring_conflict` or `no_distance`, plus which timer recorded it, the ring the timer read and the clock correction applied. |
| `GET /timers/audit` | "Which loft cheats on time": power cuts, clock drift found by checks, drift with no power cut, clock periods never checked, a clock going backwards, conflicting resends, and speeds above 2500 m/min. |
| `GET /season/birds` | "Most reliable bird": return rate, races lost, and best and average speed, kept across ring changes. |
| `GET /races`, `GET /health`, `GET /docs` | Race list, health check, Swagger UI. |

## How results are computed (short version)

1. **Every event is stored raw** and deduplicated by `timer_id+seq`, `race_id`, or
   `old+new` ring. Results are recomputed on each read by pure functions in
   `src/pigeon/domain`, so arrival order and late events can't corrupt anything.
2. **Clock periods.** A timer's events are ordered by `seq`, and each `power_on` starts a new
   period. The period before any cut is trusted. Each later period takes its correction from
   a `clock_check` in that same period.
3. **A bird's flight ends at its first entry strictly after release**, at any timer, under
   any ring linked to its entered ring through `ring_replaced`.
4. **Never publish an unprovable speed.** If that first entry falls in a period no judge has
   checked yet, the bird is left out of results until the check arrives. The report shows
   it as `pending_clock_check`.
5. Speed is `distance × 60 / seconds`, computed in exact decimal arithmetic. Birds are sorted
   by unrounded speed, ties by ring, and the speed is rounded half-up to 0.01.

## Tests

| Suite | What it proves |
|---|---|
| `tests/domain/*_oracle.py` | 35 cases with hand-computed answers, **written before the code**: power cuts, checks from another period, unresolved first entries, ring chains, forgotten swaps, rounding at exactly 0.005, ties, every permutation of the input order. |
| `tests/simulator/test_cross_check.py` | The engine reproduces the simulator's independently derived answers for 5 seeded seasons. |
| `tests/api/` | Validation, plus 24 integration tests on real Postgres: idempotency, 409s, timezone-equivalent duplicates, concurrent retries, a late `power_on` or `ring_replaced`, persistence. |
| `tests/simulator/` | Determinism, chaos coverage, the sender's retry logic, the verifier's diff. |

To run them locally without Docker: `uv sync && uv run pytest`. The Postgres tests are
skipped unless `TEST_DATABASE_URL` is set.

## Layout

```
src/pigeon/domain/     pure engine: clock.py, rings.py, results.py, audit.py, season.py
src/pigeon/api/        FastAPI app, pydantic schemas, psycopg store (plain SQL)
src/pigeon/simulator/  season generator, sender, verifier (does not import the engine)
.claude/agents/        the subagent definitions used to build this
docs/                  brief, spec, decisions, AI workflow
```

## What's missing (deliberately, within the 4-hour box)

- **Weather.** The protocol carries no weather data, so it isn't modelled. The next step
  would be a `weather` event per race, joined with season speeds.
- **Correcting a race** after it was sent: a second, different copy gets 409. Corrections
  need a versioned `race_corrected` event.
- **Timer-to-loft mapping.** The protocol has none, so an entry at any timer counts. With a
  mapping, entries at the wrong loft could be flagged.
- **Scale.** Every read re-scans the season's events. That's fine for a village club. Past
  ~100k events, cache results per race keyed on the latest `received_at`.
- No auth, no UI beyond Swagger, and the schema is created at startup instead of through
  Alembic migrations.
