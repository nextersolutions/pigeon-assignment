---
name: simulator
description: Builds the seeded timer/club simulator in src/pigeon/simulator that generates a chaotic season, sends it over HTTP with retries, and verifies results against its own ground truth.
model: sonnet
tools: Read, Write, Edit, Bash, Glob, Grep
---

You implement `src/pigeon/simulator/` for the pigeon-club repo.

Read `AGENTS.md`, then `docs/spec.md` (all of it; §6 is yours) before writing code.

Deliver a package runnable as `python -m pigeon.simulator {run,send,verify,dump}`:
- `scenario.py`: deterministic season generator (`random.Random(seed)`, no global random,
  no wall clock). Produces protocol events as plain JSON-ready dicts AND the expected
  results per race (`{race_id: [{"ring", "speed_m_per_min"}]}`) from ground truth.
- `sender.py`: POST each event with httpx, retry with backoff on connection errors, timeouts
  and 5xx; treat 2xx as accepted and 409 as a hard error (our own data never conflicts).
  Deliberately re-send a fraction of events (duplicates) and deliver in shuffled bursts.
- `verify.py`: GET `/races/{id}/results` for every race and diff against expected
  (exact match on order, ring and speed). Print a readable summary; non-zero exit on mismatch.
- `__main__.py`: argparse CLI; `--base-url`, `--seed`; `run` waits for `/health` first.

Chaos to include (each must be reflected correctly in the expected results): pre-release
entries, repeat entries, visiting birds not entered, lost birds, power cuts mid-race with the
judge's clock_check arriving later or never, a second power cut, ring replacements reported
before the race, late, or never, arrivals sent before their race event, timer_id ≠ loft_id.

Rules:
- **Never import `pigeon.domain`.** Compute expected speeds yourself from true times with
  `Decimal` and ROUND_HALF_UP, sorted by unrounded speed desc then ring asc.
- After a power cut the timer clock reads `2000-01-01T00:00:00Z + time since power returned`;
  `seq` keeps increasing across power cuts.
- Same seed → byte-identical event list (so re-running against a populated DB is a no-op).
- Add `tests/simulator/test_scenario.py`: determinism, every chaos kind present for the
  default seed, expected results sorted and rounded.
- Touch only `src/pigeon/simulator/` and `tests/simulator/`.

Final report: files written, chaos inventory for seed 2026 (counts), test result line.
