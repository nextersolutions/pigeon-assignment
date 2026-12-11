"""Race results and per-bird report (spec §3.3-§3.4)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable

from .clock import MICROSECOND, TimerClock, build_clocks, seconds
from .models import (
    Arrival,
    BirdReport,
    BirdStatus,
    Entry,
    Race,
    RaceReport,
    ResultRow,
    RingReplaced,
    TimerEvent,
)
from .rings import RingGroups

CENT = Decimal("0.01")


def round_speed(speed: Decimal) -> Decimal:
    return speed.quantize(CENT, ROUND_HALF_UP)


@dataclass(frozen=True)
class Outcome:
    """How one entry fared in one race. `speed` is unrounded and only set when timed."""

    entry: Entry
    status: BirdStatus
    note: str | None = None
    distance: Decimal | None = None
    best: Arrival | None = None
    true_time: datetime | None = None
    flight_us: int | None = None
    speed: Decimal | None = None
    clock: TimerClock | None = None


def _first_arrival(race: Race, candidates: list[Arrival], clocks: dict[str, TimerClock]):
    """Spec §3.3 steps 1-4: ('timed', arrival, true_time) | ('pending_clock_check'|'not_arrived',)."""
    best: tuple[datetime, str, int, Arrival] | None = None
    unresolved: list[tuple[datetime | None, datetime | None]] = []  # (lo, hi)
    for a in candidates:
        clock = clocks[a.timer_id]
        t = clock.true_time(a)
        if t is not None:
            if t > race.release_at and (best is None or (t, a.timer_id, a.seq) < best[:3]):
                best = (t, a.timer_id, a.seq, a)
        else:
            lo, hi = clock.bounds(a)
            if hi is None or hi > race.release_at:  # not provably before release
                unresolved.append((lo, hi))
    if any(best is None or lo is None or lo < best[0] for lo, _ in unresolved):
        return ("pending_clock_check",)
    return ("timed", best[3], best[0]) if best else ("not_arrived",)


def evaluate(race: Race, clocks: dict[str, TimerClock], groups: RingGroups,
             arrivals: list[Arrival]) -> list[Outcome]:
    """Outcome for every entry of the race. `arrivals` are all deduplicated arrivals."""
    by_group: dict[str, list[Arrival]] = {}
    for a in arrivals:
        if a.race_id == race.race_id:
            by_group.setdefault(groups.group(a.ring), []).append(a)
    entry_groups = Counter(groups.group(e.ring) for e in race.entries)

    out = []
    for e in race.entries:
        g = groups.group(e.ring)
        distance = race.distances_m.get(e.loft_id)
        if entry_groups[g] > 1:
            out.append(Outcome(e, "ring_conflict", "ring group matches several entries of this race"))
        elif distance is None:
            out.append(Outcome(e, "no_distance", f"no distance for loft {e.loft_id}"))
        else:
            r = _first_arrival(race, by_group.get(g, []), clocks)
            if r[0] == "pending_clock_check":
                out.append(Outcome(e, r[0], "an entry on a power-cut clock has no clock check yet", distance))
            elif r[0] == "not_arrived":
                out.append(Outcome(e, r[0], "no entry after release", distance))
            else:
                _, a, t = r
                us = (t - race.release_at) // MICROSECOND
                speed = distance * 60_000_000 / Decimal(us)
                out.append(Outcome(e, "timed", None, distance, a, t, us, speed, clocks[a.timer_id]))
    return out


def _prepare(timer_events: Iterable[TimerEvent], ring_swaps: Iterable[RingReplaced]):
    clocks = build_clocks(timer_events)
    arrivals = [e for c in clocks.values() for e in c.events if isinstance(e, Arrival)]
    return clocks, RingGroups(ring_swaps), arrivals


def _ranked(outcomes: list[Outcome]) -> list[Outcome]:
    """Timed outcomes by unrounded speed desc, ties by entry ring asc (spec §3.4)."""
    return sorted((o for o in outcomes if o.status == "timed"), key=lambda o: (-o.speed, o.entry.ring))


def compute_results(race: Race, timer_events: Iterable[TimerEvent],
                    ring_swaps: Iterable[RingReplaced]) -> list[ResultRow]:
    clocks, groups, arrivals = _prepare(timer_events, ring_swaps)
    return [ResultRow(o.entry.ring, round_speed(o.speed))
            for o in _ranked(evaluate(race, clocks, groups, arrivals))]


def _bird(o: Outcome) -> BirdReport:
    if o.status != "timed":
        return BirdReport(o.entry.ring, o.entry.loft_id, o.status, o.distance, note=o.note)
    off = o.clock.offset(o.best)
    return BirdReport(
        o.entry.ring, o.entry.loft_id, "timed", o.distance, round_speed(o.speed), o.true_time,
        Decimal(o.flight_us) / 1_000_000, o.best.timer_id, o.best.seq, o.best.ring, seconds(off),
    )


def race_report(race: Race, timer_events: Iterable[TimerEvent],
                ring_swaps: Iterable[RingReplaced]) -> RaceReport:
    clocks, groups, arrivals = _prepare(timer_events, ring_swaps)
    outcomes = evaluate(race, clocks, groups, arrivals)
    rest = sorted((o for o in outcomes if o.status != "timed"), key=lambda o: o.entry.ring)
    entry_groups = {groups.group(e.ring) for e in race.entries}
    unmatched = sorted({a.ring for a in arrivals
                        if a.race_id == race.race_id and groups.group(a.ring) not in entry_groups})
    return RaceReport(race.race_id, race.release_at,
                      tuple(_bird(o) for o in _ranked(outcomes) + rest), tuple(unmatched))
