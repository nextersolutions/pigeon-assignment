"""Timer audit (spec §3.5). `seq_conflict` is added by the API layer."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Iterable

from .clock import TimerClock, build_clocks, seconds
from .models import (
    Anomaly,
    Arrival,
    ClockCheck,
    ClockCheckSummary,
    PowerOn,
    Race,
    RingReplaced,
    TimerAudit,
    TimerEvent,
)
from .results import _prepare, evaluate

TOLERANCE = Decimal(1)  # seconds


def _clock_anomalies(clock: TimerClock) -> list[Anomaly]:
    out: list[Anomaly] = []
    checks: dict[int, list[ClockCheck]] = defaultdict(list)
    first_arrival: dict[int, Arrival] = {}
    prev = None
    for e in clock.events:
        p = clock.period[e.seq]
        if isinstance(e, ClockCheck):
            checks[p].append(e)
        elif isinstance(e, Arrival):
            first_arrival.setdefault(p, e)
        if prev is not None and clock.period[prev.seq] == p and e.clock < prev.clock:
            out.append(Anomaly("clock_went_backwards", e.seq,
                               f"clock {e.clock.isoformat()} is earlier than seq {prev.seq}"))
        prev = e
    for p, cs in sorted(checks.items()):
        drifts = [seconds(c.true_time - c.clock) for c in cs]
        if p == 0 and abs(drifts[0]) > TOLERANCE:
            out.append(Anomaly("drift_without_power_cut", cs[0].seq,
                               f"clock off by {drifts[0]} s with no power cut"))
        for c, d in zip(cs[1:], drifts[1:]):
            if abs(d - drifts[0]) > TOLERANCE:
                out.append(Anomaly("inconsistent_clock_checks", c.seq,
                                   f"drift {d} s disagrees with {drifts[0]} s from seq {cs[0].seq}"))
    for p, a in sorted(first_arrival.items()):
        if p >= 1 and p not in checks:
            out.append(Anomaly("unresolved_period", a.seq, f"period {p} has arrivals but no clock check"))
    return out


def timer_audit(timer_events: Iterable[TimerEvent], races: Iterable[Race],
                ring_swaps: Iterable[RingReplaced],
                implausible_speed_m_per_min: Decimal = Decimal(2500)) -> list[TimerAudit]:
    clocks, groups, arrivals = _prepare(timer_events, ring_swaps)
    implausible: dict[str, list[Anomaly]] = defaultdict(list)
    for race in sorted(races, key=lambda r: r.race_id):
        for o in evaluate(race, clocks, groups, arrivals):
            if o.status == "timed" and o.speed > implausible_speed_m_per_min:
                implausible[o.best.timer_id].append(Anomaly(
                    "implausible_speed", o.best.seq,
                    f"{o.entry.ring} in {race.race_id}: {o.speed:.2f} m/min"))
    result = []
    for timer_id, clock in clocks.items():
        summaries = tuple(
            ClockCheckSummary(e.seq, clock.period[e.seq], seconds(e.true_time - e.clock))
            for e in clock.events if isinstance(e, ClockCheck))
        result.append(TimerAudit(
            timer_id, len(clock.events), sum(isinstance(e, PowerOn) for e in clock.events),
            summaries, tuple(_clock_anomalies(clock) + implausible[timer_id])))
    return result
