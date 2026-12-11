# Decisions and assumptions

The brief says questions won't be answered. Every gap below was settled in a design interview
(orchestrator proposes, a human decides) before code was written. "Q" numbers refer to that
interview, summarised in [`ai-workflow.md`](ai-workflow.md).

## Stack

| Decision | Why |
|---|---|
| **Python 3.12 + FastAPI** (Q1) | Fastest to build correctly in 4 h. A reviewer can read it in 30 min. Swagger UI at `/docs` comes free, and `Decimal` is in the standard library. |
| **PostgreSQL 16** (Q2) via **psycopg 3 + plain SQL** (Q17) | Uses only the official multi-arch image. Primary keys plus `ON CONFLICT DO NOTHING` give idempotency that is safe under concurrent retries. The schema is 4 tables, so an ORM would add more code than it saves. |
| **Schema via idempotent DDL at startup** (Q18) | Enough for v1. Alembic is the next step once the schema has to evolve. |
| **uv + lockfile** (Q19) | Reproducible, fast Docker builds. |
| **One image** for the app, simulator and tests | One build, so the code the tests run is the code that ships. A production setup would split runtime and dev images. |

## Architecture

**Raw event log, compute on read (Q3).** We store events as received (deduplicated) and
derive everything from them on each `GET`.
- Arrival order then has no effect, and a `power_on` or `ring_replaced` that arrives late
  simply corrects the next read.
- Incremental projections would have to replay history on every late event. That is where
  bugs come from.
- Cost: every read re-scans the season's events. For a village club that is thousands of
  rows, not millions.
- If it ever matters: cache per race, invalidated by the event `received_at` watermark.

## Protocol interpretation

| # | Gap in the brief | Decision |
|---|---|---|
| A1 | Which timer belongs to which loft? The protocol never says. (Q4) | **Any timer counts.** `timer_id` is opaque. Requiring `timer_id == loft_id` would silently drop every bird if the reviewers' ids differ. |
| A2 | How do we order events of one timer? | By `seq`. It is the only reliable chronology because clocks can be wrong. |
| A3 | Which events does a `clock_check` correct? | Those in its **period**: from the preceding `power_on` (by `seq`) up to the next one. Period 0 (before any power cut) has offset 0, as the brief guarantees. |
| A4 | An arrival whose true time can't be known yet: a period with no `clock_check`. (Q5) | **The bird is left out of results** until the check arrives. The report says `pending_clock_check`. We never publish a speed we can't prove. |
| A5 | An unresolved arrival that might be the bird's first entry, while a later entry is resolved. | **Still pending.** Using the later entry would understate the speed. We bound unresolved times by same-timer neighbours (`seq`) with known times, so a provably pre-release entry doesn't block. |
| A6 | A `clock_check` shows drift before any power cut. (Q14) | **The clock is trusted** (the brief says it's correct) and the audit flags `drift_without_power_cut`: tampering, or a lost `power_on`. |
| A7 | Several checks in one period disagree. | Use the lowest-`seq` one and flag `inconsistent_clock_checks`. |
| A8 | `ring_replaced` has no timestamp, may be late or never sent. | **Ring groups** (union-find). An arrival under any ring of the group belongs to the bird. Output uses the ring from `entries`. A forgotten swap leaves the bird `not_arrived`, with the unknown ring listed in `unmatched_rings`. |
| A9 | One ring group covers two entries of the same race. (Q21) | Both get `ring_conflict` and are not timed. Guessing would credit the wrong bird. |
| A10 | Same `timer_id+seq` with a different payload. (Q6) | The first one stays, the second gets **409** and is logged. It surfaces in the audit as `seq_conflict`. Identical retries get 200. |
| A11 | A `race` re-sent with different content. (Q7) | The first one wins, the second gets **409**. Race events carry no `seq`, so "last" would depend on arrival order. |
| A12 | An entry exactly at `release_at`. | Ignored. "After that release" means strictly after, and zero flight time can't give a speed. |
| A13 | An arrival tagged with another `race_id`. | Ignored for this race. The timer's tag is authoritative. |
| A14 | Rounding. (Q8) | Exact `Decimal` arithmetic on microseconds, `ROUND_HALF_UP` to 0.01. Floats would give 1000.00 for 1000.005. |
| A15 | Ordering and ties. (Q15) | Sort on the **unrounded** speed, descending; ties by ring, ascending. |
| A16 | Loft with no distance. | The bird gets `no_distance` and is not timed. |
| A17 | Timestamp formats. (Q20) | Any ISO 8601 with an offset is accepted and normalised to UTC. Timestamps without a timezone get 422. Extra JSON fields are ignored. |
| A18 | Unknown race in `GET /results`. | 404. A known race with no arrivals returns `[]`. |
| A19 | Out-of-range or unstorable input: `seq` ≥ 2⁶³, NUL characters, epoch-number timestamps. | 422 at validation, never a 500 from the database. A sender would retry a 500 forever. |
| A20 | Timestamps with more than 6 fractional digits. | Truncated to microseconds, Python's precision. Timers that resolve finer than a microsecond are not realistic. |

## Disputes we settle (Q9)

- **"Why is my bird missing / slow?"** `GET /races/{id}/report` lists every entered bird with
  its status, which timer and `seq` recorded it, the ring the timer saw, and the clock
  correction applied.
- **"Which loft cheats on time?"** `GET /timers/audit` lists power cuts, measured clock drift,
  drift with no power cut, periods never checked, clocks going backwards, conflicting
  resends, and speeds above 2500 m/min (≈150 km/h; racing pigeons rarely sustain much over
  ~1800 m/min).
- **"Which bird is most reliable / keeps getting lost?"** `GET /season/birds` gives the
  return rate (pending races don't count against a bird), lost count, and best and average
  speed. A bird keeps its history across ring replacements.
- **Weather — not settled.** There is no weather data in the protocol. Inventing an input
  would only produce numbers that look authoritative. The next step would be a `weather`
  event per race (wind direction and speed at the release point), joined against season
  speeds.

## Simulator (Q10)

The simulator generates a deterministic, seeded season with chaos, sends it with retries,
duplicates and shuffled bursts, then **verifies** `/results` against its own ground truth. It
deliberately doesn't import the domain engine, so it serves as an independent second
implementation of the rules. Running it again is a no-op because every event is an identical
duplicate.

## Out of scope

Authentication, multi-club tenancy, editing or correcting races after the fact (needs a
versioned `race_corrected` event), a UI beyond Swagger (Q11), and horizontal scaling.
