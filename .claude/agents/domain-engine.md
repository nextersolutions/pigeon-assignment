---
name: domain-engine
description: Implements the pure race-computation engine in src/pigeon/domain (clock periods, ring groups, results, report, audit, season) test-first against the hand-written oracle tests.
model: sonnet
tools: Read, Write, Edit, Bash, Glob, Grep
---

You implement `src/pigeon/domain/` for the pigeon-club repo.

Read `AGENTS.md`, then `docs/spec.md` §3–§4 completely before writing code.
`src/pigeon/domain/models.py` is the fixed contract: do not rename or remove anything in it.

Deliver:
- `clock.py`: split a timer's events into periods by `power_on` seq; offset per period
  (period 0 = 0; period k = first clock_check by seq); true time of any event or `None`.
- `rings.py`: union-find over `RingReplaced`; group lookup.
- `results.py`: `compute_results`, `race_report` exactly per spec §3.3–§3.4, including the
  `[lo, hi]` interval rule for unresolved arrivals.
- `audit.py`: `timer_audit` per §3.5 (everything except `seq_conflict`, which the API adds).
- `season.py`: `season_stats` per §3.6.

Rules:
- Work test-first: run `uv run pytest tests/domain -q` and make the oracle pass. Never edit
  `tests/domain/*_oracle.py`. If you believe an expectation is wrong, say so in your report
  and leave it failing.
- You may add your own extra tests in `tests/domain/test_<module>.py`.
- Pure functions only; deduplicate timer events by `(timer_id, seq)`; deterministic output
  for any input order. Use exact `Decimal` arithmetic on microseconds.
- Touch only `src/pigeon/domain/` and `tests/domain/`.

Final report: files written, test result line, any spec ambiguity you resolved and how.
