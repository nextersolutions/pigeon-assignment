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
| 4 | Domain engine, test-first against the oracle | Sonnet `domain-engine` | _in progress_ |
| 4 | Simulator, independent oracle (run in parallel with the domain engine, separate folders) | Sonnet `simulator` | _in progress_ |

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
