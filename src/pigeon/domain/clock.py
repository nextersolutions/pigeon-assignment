"""Per-timer clock periods and true-time resolution (spec §3.1)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Iterable

from .models import ClockCheck, PowerOn, TimerEvent

MICROSECOND = timedelta(microseconds=1)


def seconds(delta: timedelta) -> Decimal:
    """Exact seconds of a timedelta."""
    return Decimal(delta // MICROSECOND) / 1_000_000


def dedupe(events: Iterable[TimerEvent]) -> list[TimerEvent]:
    """One event per (timer_id, seq); a conflicting repeat is resolved deterministically."""
    seen: dict[tuple[str, int], TimerEvent] = {}
    for e in sorted(events, key=lambda e: (e.timer_id, e.seq, repr(e))):
        seen.setdefault((e.timer_id, e.seq), e)
    return list(seen.values())


class TimerClock:
    """Periods, offsets and true times of one timer's (deduplicated) events."""

    def __init__(self, events: Iterable[TimerEvent]):
        self.events = sorted(events, key=lambda e: e.seq)
        self.period: dict[int, int] = {}  # seq -> period index (each power_on starts one)
        n = 0
        for e in self.events:
            n += isinstance(e, PowerOn)
            self.period[e.seq] = n
        # Period 0 is trusted (offset 0); period k >= 1 takes its lowest-seq clock_check.
        self.offsets: dict[int, timedelta] = {0: timedelta(0)}
        for e in self.events:
            if isinstance(e, ClockCheck):
                self.offsets.setdefault(self.period[e.seq], e.true_time - e.clock)

    def offset(self, e: TimerEvent) -> timedelta | None:
        return self.offsets.get(self.period[e.seq])

    def true_time(self, e: TimerEvent) -> datetime | None:
        """True time of an event, or None if its period is unresolved."""
        if isinstance(e, ClockCheck):
            return e.true_time
        off = self.offset(e)
        return None if off is None else e.clock + off

    def bounds(self, e: TimerEvent) -> tuple[datetime | None, datetime | None]:
        """[lo, hi] for the true time of an unresolved event, from same-timer neighbours
        by seq whose true time is known (None = unbounded). Spec §3.3."""
        lo = [t for x in self.events if x.seq < e.seq and (t := self.true_time(x))]
        hi = [t for x in self.events if x.seq > e.seq and (t := self.true_time(x))]
        return (max(lo) if lo else None, min(hi) if hi else None)


def build_clocks(events: Iterable[TimerEvent]) -> dict[str, TimerClock]:
    by_timer: dict[str, list[TimerEvent]] = defaultdict(list)
    for e in dedupe(events):
        by_timer[e.timer_id].append(e)
    return {t: TimerClock(evs) for t, evs in sorted(by_timer.items())}
