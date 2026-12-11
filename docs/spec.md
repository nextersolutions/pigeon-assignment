# Specification — Pigeon Club race engine

This is the single source of truth for every agent and human working on this repo.
The original brief is in [`task.md`](task.md). Every decision here was settled in a
design interview before any code was written; the reasoning is in
[`decisions.md`](decisions.md).

## 1. Architecture in one paragraph

The app stores raw events in PostgreSQL (append-only, deduplicated) and computes
everything — results, per-bird report, timer audit, season stats — **on read**, as a
pure function of the stored events (`pigeon.domain`). Because nothing is derived at
write time, arrival order, late bursts, late `power_on` and late `ring_replaced`
events cannot corrupt state: the next read simply sees more facts.

```
timers / club / owners ──POST /events──▶ api (FastAPI) ──▶ store (psycopg, Postgres)
                                           │
               GET /races/... ◀── domain (pure Python, no I/O) ◀── load all relevant events
```

## 2. Package layout

```
src/pigeon/
  domain/            pure functions, no I/O, no framework imports
    models.py        input dataclasses (fixed — do not change signatures)
    clock.py         per-timer clock periods and true-time resolution
    rings.py         ring identity groups (union-find over ring_replaced)
    results.py       compute_results(), race_report()
    audit.py         timer_audit()
    season.py        season_stats()
  api/               FastAPI app, pydantic schemas, psycopg store
  simulator/         seeded season generator, sender, verifier (independent oracle)
tests/
  domain/            hand-written oracle cases (written by the orchestrator, not by implementers)
  api/               integration tests against real Postgres
  simulator/         simulator-vs-domain cross-check
```

## 3. Domain rules

All datetimes are timezone-aware UTC. All distances and speeds are `Decimal`.

### 3.1 Clock periods (per timer)

- A timer's events (`arrival`, `power_on`, `clock_check`) are ordered by `seq`.
  `seq` order is the real chronological order of events within one timer.
- Each `power_on` starts a new **period**. Period 0 = events with `seq` lower than the
  first `power_on`. Period k = events with `seq >= power_on_k.seq` and
  `< power_on_{k+1}.seq`. The `power_on` event belongs to the period it starts.
- **Period 0 offset is 0** (the clock is correct until the first power cut). A
  `clock_check` in period 0 that shows drift does **not** change this; it is an audit
  anomaly (`drift_without_power_cut`).
- **Period k ≥ 1 offset** = `true_time − clock` of the `clock_check` with the lowest
  `seq` in that period. If the period has no `clock_check`, the period is
  **unresolved**: true times of all its events are unknown. Several checks in one period
  that disagree by more than 1 second → audit anomaly `inconsistent_clock_checks`
  (the lowest-seq one is still used).
- True time of an event in a resolved period = `clock + offset`. A `clock_check`'s own
  true time is its `true_time` field (always known, even in period 0).

### 3.2 Ring identity

- Every `ring_replaced(old, new)` links two rings. Rings connected through any chain of
  links form one **ring group** = one bird (union-find, undirected). Swaps carry no
  timestamp; since rings never change during a race, an arrival with any ring of the
  group belongs to that bird.
- For a race, each entry's group is looked up. If one group contains the rings of **two
  or more entries of the same race**, all those entries get status `ring_conflict` and
  are not timed.
- Results always report the ring exactly as written in `entries`.

### 3.3 Timing one bird in one race

Candidates = all `arrival` events (any timer — there is no timer→loft mapping in the
protocol) with `race_id == race.race_id` and `ring` in the bird's ring group.

Each candidate gets an interval `[lo, hi]` for its true time:
- resolved candidate (its period is resolved): `lo = hi = true time`.
- unresolved candidate: `lo` = max true time of any **same-timer** event with lower
  `seq` whose true time is known (else `None` = −∞); `hi` = min true time of any
  same-timer event with higher `seq` whose true time is known (else `None` = +∞).
  (A `clock_check` always has a known true time; `power_on`/`arrival` only when their
  period is resolved.)

Then:
1. Drop candidates known to be at/before release: resolved with `t <= release_at`, or
   unresolved with `hi is not None and hi <= release_at`.
2. `best` = the resolved remaining candidate with the smallest true time (strictly after
   release). Ties: lowest `(timer_id, seq)`.
3. If some remaining **unresolved** candidate could be earlier than `best`
   (`best is None` or `lo is None or lo < best.t`) → status `pending_clock_check`
   (not in results — we never publish a speed we cannot prove).
4. Else if `best` exists → status `timed`. Else → `not_arrived`.
5. If the entry's `loft_id` has no distance in `distances_m` → status `no_distance`
   (checked before timing; never timed).

### 3.4 Speed, rounding, order

- `flight = best.t − release_at` (microsecond precision).
- `speed = distance_m × 60 / flight_seconds`, computed exactly in `Decimal`
  (`distance × 60_000_000 / flight_microseconds`).
- Sort by **unrounded** speed descending, ties by entry `ring` ascending.
- Round with `quantize(Decimal("0.01"), ROUND_HALF_UP)` only for output.
- `GET /races/{id}/results` returns only `timed` birds.

### 3.5 Timer audit (`timer_audit`)

Per timer: number of events, number of `power_on` (power cuts), list of clock checks with
`drift_seconds = true_time − clock` and the period they belong to, and anomalies:

| kind | meaning |
|---|---|
| `drift_without_power_cut` | clock_check in period 0 with \|drift\| > 1 s (tampering or a lost `power_on`) |
| `inconsistent_clock_checks` | two checks in one period disagree by > 1 s |
| `unresolved_period` | a period ≥ 1 with arrivals but no clock_check |
| `clock_went_backwards` | inside one period, a higher-seq event has an earlier clock than a lower-seq one (likely a lost `power_on`) |
| `implausible_speed` | a `timed` bird whose first entry is at this timer has speed > 2500 m/min (≈150 km/h) |
| `seq_conflict` | (added by the API layer from the rejected-events log) same `timer_id+seq` sent with different payload |

### 3.6 Season stats (`season_stats`)

One row per bird (ring group that appears in at least one race's entries):
`rings` (sorted), `races_entered`, `races_timed`, `races_pending`, `races_lost`
(= `not_arrived`), `return_rate = timed / (timed + lost)` (None if 0 — pending, `ring_conflict`
and `no_distance` races are data problems, not the bird's fault),
`best_speed`, `avg_speed` (over timed races, rounded half-up to 0.01).
Races ordered by `release_at`.

## 4. Fixed domain interface

`pigeon/domain/models.py` defines the input types (already written; do not change
field names). Implementers must provide exactly these functions:

```python
# pigeon/domain/results.py
def compute_results(race: Race, timer_events: Iterable[TimerEvent],
                    ring_swaps: Iterable[RingReplaced]) -> list[ResultRow]
def race_report(race: Race, timer_events: Iterable[TimerEvent],
                ring_swaps: Iterable[RingReplaced]) -> RaceReport

# pigeon/domain/audit.py
def timer_audit(timer_events: Iterable[TimerEvent], races: Iterable[Race],
                ring_swaps: Iterable[RingReplaced],
                implausible_speed_m_per_min: Decimal = Decimal(2500)) -> list[TimerAudit]

# pigeon/domain/season.py
def season_stats(races: Iterable[Race], timer_events: Iterable[TimerEvent],
                 ring_swaps: Iterable[RingReplaced]) -> list[BirdSeason]
```

`RaceReport`, `BirdReport`, `TimerAudit`, `Anomaly`, `BirdSeason` are frozen dataclasses
defined in `models.py`. Every function must give identical output for any permutation of
its inputs.

## 5. HTTP API

| Method & path | Behaviour |
|---|---|
| `POST /events` | One JSON event. `200 {"status":"accepted"}` for new, `200 {"status":"duplicate"}` for an identical repeat, `409` for a conflicting repeat (logged in `rejected_events`), `422` for invalid payload. |
| `GET /races` | List of races (`race_id`, `release_at`, number of entries). |
| `GET /races/{race_id}/results` | Protocol output: `[{"ring": str, "speed_m_per_min": number}]`, JSON number with 2 decimals. `404` if race unknown. |
| `GET /races/{race_id}/report` | Per-bird status and timing trace (`RaceReport`). |
| `GET /timers/audit` | `TimerAudit` for every timer, plus `seq_conflict` anomalies. |
| `GET /season/birds` | `BirdSeason` rows. |
| `GET /health` | `200` when the DB is reachable. |
| `GET /docs` | Swagger UI (FastAPI built-in). |

### 5.1 Validation

Pydantic model per `type` (discriminated union). Required fields enforced; extra fields
ignored. Timestamps: any ISO 8601 with an offset (normalised to UTC); timestamps without a
timezone are rejected. `distances_m` values must be > 0. `seq` must be an integer ≥ 0.
`entries` must be non-empty with unique rings.

### 5.2 Idempotency and conflicts

| Event | Key | Identical repeat | Different payload |
|---|---|---|---|
| `arrival`, `power_on`, `clock_check` | `(timer_id, seq)` | 200 duplicate | 409, first stays |
| `race` | `race_id` | 200 duplicate | 409, first stays |
| `ring_replaced` | `(old_ring, new_ring)` | 200 duplicate | — |

"Identical" is compared on the **normalised** payload (UTC timestamps, Decimal distances),
so `"2026-06-01T07:00:00Z"` and `"2026-06-01T09:00:00+02:00"` are the same. Enforced by
primary keys + `INSERT ... ON CONFLICT DO NOTHING`, so concurrent retries are safe.

### 5.3 Storage

```sql
timer_events(timer_id text, seq bigint, type text, payload jsonb, received_at timestamptz,
             PRIMARY KEY (timer_id, seq))
races(race_id text PRIMARY KEY, payload jsonb, received_at timestamptz)
ring_swaps(old_ring text, new_ring text, received_at timestamptz, PRIMARY KEY (old_ring, new_ring))
rejected_events(id bigserial PRIMARY KEY, kind text, key text, payload jsonb,
                reason text, received_at timestamptz)
```

Schema is created by idempotent DDL at app start-up. Data lives in the named volume
`pgdata`, so it survives `docker compose down` / `up` (only `down -v` deletes it).

## 6. Simulator

`python -m pigeon.simulator <command>`:

- `run --base-url URL --seed N` — generate, send, then verify (exit 1 on any mismatch).
- `send` / `verify` — the two halves separately.
- `dump --seed N --out FILE` — write the generated events and expected results to JSON.

It generates a deterministic season (same seed → byte-identical events) for a club of
lofts, each with its own timer (`timer_id` ≠ `loft_id` on purpose), and races with
different release points. Built-in chaos: pre-release and repeat entries, visiting
birds not entered, lost birds, power cuts during races with `clock_check` sent later
(sometimes hours later, sometimes never), ring replacements reported late or never,
shuffled delivery order, bursts, duplicate sends and retries with backoff.

**The simulator is an independent oracle.** It must not import `pigeon.domain`. It
derives expected results from its own ground truth (it knows every true time), applying
the same publication rule: a bird whose first post-release entry fell in a period whose
clock was never checked, or whose ring swap was never reported, is expected to be absent
from results. `verify` fetches `/races/{id}/results` for every race and diffs.

Re-running the simulator against a database that already holds the season must be a no-op
(every event is an identical duplicate) and `verify` must still pass.
