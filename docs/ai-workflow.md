# How AI agents built this repo

**Setup.** Claude Code. The orchestrator runs on **Claude Opus 5.5**. Every implementing and
reviewing subagent runs on **Claude Sonnet 5.5**. Each subagent's definition is committed
in [`.claude/agents/`](../.claude/agents) and they all share [`AGENTS.md`](../AGENTS.md).
Every commit made with an agent carries a `Co-Authored-By: Claude` trailer, so `git log`
shows the steps.

## Principle: the human decides, the orchestrator specifies and checks, the agents build

The agents never decide what "correct" means:
- A human settles every decision in a design interview.
- The orchestrator writes the spec and **hand-writes the oracle tests before any
  implementation exists**.
- Implementers may not edit the oracle tests.
- A separate, read-only reviewer then hunts for wrong results.
- The simulator is a second, independent implementation of the rules. It does not import
  the engine, so the two cross-check each other.

## Timeline

| # | Step | Who | Output |
|---|---|---|---|
| 1 | Design interview ("grilling"): 24 questions in 6 rounds, each with a recommended answer | Opus asks, human decides | [`decisions.md`](decisions.md) |
| 2 | Spec, domain contract (`models.py`), Docker/compose, agent definitions | Opus | commit `Spec, decisions and project skeleton…` |
| 3 | Oracle tests: 30+ hand-computed cases (clock periods, unresolved arrivals, ring chains, rounding at 0.005, ties, order-independence) | Opus | commit `Hand-written oracle tests…` |
| 4a | Domain engine, test-first against the oracle | Sonnet `domain-engine` | 35/35 oracle tests green on its first run; the oracle was not touched. The agent flagged that `return_rate` counted data problems against a bird. Opus changed that rule in the spec and the code. |
| 4b | Simulator, independent oracle (run in parallel with 4a, in separate folders) | Sonnet `simulator` | 40 unit tests, and a chaos inventory for seed 2026 |
| 5 | API + Postgres store (started as soon as 4a landed, alongside 4b) | Sonnet `api-persistence` | 17 schema tests, plus 24 integration tests that run in Docker |
| 6 | Cross-check: the engine vs the simulator's ground truth over 5 seeds | Opus | Both implementations agree on every race |
| 7 | Adversarial review (read-only, wrote probe scripts outside the repo) | Sonnet `reviewer` | No wrong-result input found. Three real defects, listed below. |
| 8 | Fixes for the review findings, each with a regression test | Opus | O(n) clock bounds; 422 for bigint overflow, NUL characters and epoch timestamps |
| 9 | End-to-end check in Docker: `scripts/verify.sh`, a fresh `git clone` into a clean folder, and the full stack on `linux/arm64` under emulation | Opus | All green. The arm64 run exposed a wall-clock performance assertion (4.6 s under QEMU) and a tight healthcheck. Both are fixed: the test now checks the growth ratio, and the healthcheck has a start period. |

### What the reviewer caught (and the tests didn't)

1. **Quadratic `TimerClock.bounds`.** A long unchecked power-cut period with many repeat
   entries took seconds at N = 2000 and minutes at 50 000. It now uses a precomputed prefix
   max and suffix min (`tests/domain/test_performance.py`).
2. **`seq` ≥ 2⁶³ passed validation**, then failed in Postgres `bigint`. That gives a 500,
   which senders retry forever. It is now a 422.
3. **NUL characters and epoch-number timestamps were accepted.** They are now 422.

The reviewer's own timing probe kept running for a few minutes after it reported. The orchestrator's
attempt to stop it was blocked by the permission policy, and it later exited on its own.
That's a reminder that agent-spawned processes need a timeout.

## The design interview (summary)

Opus found these edge cases in the brief before asking anything:
- clock periods split by `power_on`
- arrivals whose true time can't be known yet
- `seq` as the only reliable chronology
- a late `power_on` that changes earlier conclusions
- ring chains and forgotten swaps
- missing `timer→loft` mapping
- race and swap events having no `seq`
- drift before any power cut
- rounding and ties

Each question came with a recommended option and its consequences. All 24 settled answers are
recorded, with reasons, in [`decisions.md`](decisions.md). The human accepted every
recommendation.

## Incident: Windows bugcheck while running Python from the agent

**What happened.** The first local `uv sync` + `pytest` run blue-screened the author's
Windows 10 machine.

**Diagnosis.** The orchestrator read the event log, then analysed the full dump the human ran
through WinDbg:
- stop code `0x50` in `bindflt.sys!BfMergeEnumerationContexts`, process `python.exe`
- the Claude desktop app is MSIX-packaged, so `%AppData%` access from its child processes is
  virtualised through the Bind Filter driver
- the interpreter, uv's cache and uv's Python installs all lived under `%AppData%`
- two earlier crashes with the same stop code matched the pattern

**Fix (local only, nothing in the repo depends on it).** All uv, Python and temp file activity
moved to `D:\tools`: `UV_CACHE_DIR`, `UV_PYTHON_INSTALL_DIR`, `TMP`, and
`PYTHONNOUSERSITE`. The venv was rebuilt on a uv-managed Python 3.12. Every subagent prompt
starts by sourcing that environment. Reviewers run everything in Docker, so they are not
affected.

## How to rerun the agents

The subagents are plain Claude Code agent definitions. From the repo root, in Claude Code:

```
> Use the reviewer agent to look for event sequences that give wrong /results.
> Use the domain-engine agent to make tests/domain pass.
```

Each definition pins `model: sonnet`, lists its allowed tools, and names the only directories
it may touch. That is how two agents could work in parallel in one checkout without merge
conflicts.

## What worked, what I'd change

- **Writing the oracle before the code paid off.** The domain agent's first run was green
  against answers it couldn't influence. The simulator's independent ground truth then
  agreed on 5 seasons, so the engine was checked twice from two directions.
- **A read-only reviewer finds a different class of bug.** It found no wrong results (the
  oracle covered those), but it found performance and validation-boundary failures that
  example-based tests didn't target.
- **Running on another platform finds yet another class.** The arm64 emulation run caught
  timing assumptions that every native run passed.
- **Next time:** give agent-spawned processes a hard timeout. Also start Docker before the
  build phase, so the integration tests run as soon as the API agent finishes, not at the
  end.
