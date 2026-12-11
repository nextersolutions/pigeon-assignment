"""Season stats per bird (spec §3.6)."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Iterable

from .models import BirdSeason, Race, RingReplaced, TimerEvent
from .results import _prepare, evaluate, round_speed


def season_stats(races: Iterable[Race], timer_events: Iterable[TimerEvent],
                 ring_swaps: Iterable[RingReplaced]) -> list[BirdSeason]:
    clocks, groups, arrivals = _prepare(timer_events, ring_swaps)
    # group id -> race_id -> outcome (a conflicted group has several entries; any one will do)
    per_bird: dict[str, dict[str, object]] = defaultdict(dict)
    for race in sorted(races, key=lambda r: (r.release_at, r.race_id)):
        for o in evaluate(race, clocks, groups, arrivals):
            per_bird[groups.group(o.entry.ring)].setdefault(race.race_id, o)

    rows = []
    for g, outcomes in per_bird.items():
        statuses = [o.status for o in outcomes.values()]
        speeds = [o.speed for o in outcomes.values() if o.status == "timed"]
        timed, lost = len(speeds), statuses.count("not_arrived")
        rows.append(BirdSeason(
            rings=groups.rings(g),
            races_entered=len(statuses),
            races_timed=timed,
            races_pending=statuses.count("pending_clock_check"),
            races_lost=lost,
            # Only races the bird decided count: pending/ring_conflict/no_distance are data issues.
            return_rate=Decimal(timed) / (timed + lost) if timed + lost else None,
            best_speed=round_speed(max(speeds)) if speeds else None,
            avg_speed=round_speed(sum(speeds) / timed) if speeds else None,
        ))
    return sorted(rows, key=lambda b: b.rings)
