"""Cross-check: the domain engine vs the simulator's independent ground truth.

The simulator never imports pigeon.domain; it derives expected results from the true times it
generated. Feeding its delivered events (shuffled, duplicated, late) through the real parser and
engine must reproduce them exactly, for several seeds. Written by the orchestrator.
"""

from decimal import Decimal

import pytest

from pigeon.api.schemas import EventAdapter, to_domain
from pigeon.domain.models import Race, RingReplaced
from pigeon.domain.results import compute_results
from pigeon.simulator import build_season


def split(events):
    races, timer_events, swaps = {}, [], []
    for raw in events:
        obj = to_domain(EventAdapter.validate_python(raw))
        if isinstance(obj, Race):
            races.setdefault(obj.race_id, obj)
        elif isinstance(obj, RingReplaced):
            swaps.append(obj)
        else:
            timer_events.append(obj)
    return races, timer_events, swaps


@pytest.mark.parametrize("seed", [2026, 1, 7, 42, 1234])
def test_engine_matches_simulator_ground_truth(seed):
    season = build_season(seed)
    races, timer_events, swaps = split(season.delivery)
    assert set(races) == set(season.expected)
    for race_id, race in races.items():
        got = [(r.ring, r.speed_m_per_min) for r in compute_results(race, timer_events, swaps)]
        want = [(r["ring"], Decimal(r["speed_m_per_min"])) for r in season.expected[race_id]]
        assert got == want, f"seed {seed}, race {race_id}"
