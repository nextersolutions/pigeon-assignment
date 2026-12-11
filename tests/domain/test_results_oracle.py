"""Oracle cases for race results — written by hand by the orchestrator BEFORE any
implementation existed (docs/ai-workflow.md). Implementers must not edit expected
values; if a case looks wrong, raise it, don't "fix" it.

Every expected speed below is worked out in the comment next to it.
Convention: release 2026-06-01T06:00:00Z, loft L1 = 120 000 m, so a bird home at
07:40:00 flew 100 min -> 1200.00 m/min.
"""

import itertools
import random
from datetime import datetime
from decimal import Decimal as D

import pytest

from pigeon.domain.models import Arrival, ClockCheck, Entry, PowerOn, Race, RingReplaced
from pigeon.domain.results import compute_results, race_report

DAY = "2026-06-01"
RESET = "2000-01-01"  # what a timer clock shows after a power cut (any value works)


def at(hms: str, day: str = DAY) -> datetime:
    return datetime.fromisoformat(f"{day}T{hms}+00:00")


def rc(hms: str) -> datetime:
    """A reading of a clock that was reset by a power cut."""
    return at(hms, RESET)


def race(entries, distances=None, release="06:00:00", race_id="R1") -> Race:
    distances = distances if distances is not None else {"L1": 120000}
    return Race(
        race_id=race_id,
        release_at=at(release),
        entries=tuple(Entry(r, l) for r, l in entries),
        distances_m={k: D(str(v)) for k, v in distances.items()},
    )


def arr(seq, ring, clock, timer="T1", race_id="R1") -> Arrival:
    return Arrival(timer_id=timer, seq=seq, race_id=race_id, ring=ring, clock=clock)


def rows(results):
    return [(r.ring, r.speed_m_per_min) for r in results]


def status_of(report, ring):
    return next(b for b in report.birds if b.ring == ring).status


# --------------------------------------------------------------------------- basics


def test_basic_two_birds_fastest_first():
    r = race([("A", "L1"), ("B", "L2")], {"L1": 120000, "L2": 99000})
    events = [
        arr(1, "A", at("07:40:00")),  # 120000 / 100 min = 1200.00
        arr(1, "B", at("07:30:00"), timer="T2"),  # 99000 / 90 min = 1100.00
    ]
    assert rows(compute_results(r, events, [])) == [("A", D("1200.00")), ("B", D("1100.00"))]


def test_only_first_entry_strictly_after_release_counts():
    r = race([("A", "L1")])
    events = [
        arr(1, "A", at("05:50:00")),  # before release: ignored
        arr(2, "A", at("06:00:00")),  # exactly at release: ignored (would be /0)
        arr(3, "A", at("07:35:00")),  # first after release: 95 min -> 1263.157894.. -> 1263.16
        arr(4, "A", at("07:50:00")),  # repeat entry: ignored
    ]
    assert rows(compute_results(r, events, [])) == [("A", D("1263.16"))]


def test_ignores_birds_not_entered_and_other_races():
    r = race([("A", "L1")])
    events = [
        arr(1, "X", at("06:30:00")),  # not entered
        arr(2, "A", at("06:20:00"), race_id="R2"),  # other race (would give 6000 m/min)
        arr(3, "A", at("07:40:00")),
    ]
    assert rows(compute_results(r, events, [])) == [("A", D("1200.00"))]


def test_bird_that_never_arrives_is_absent():
    r = race([("A", "L1"), ("B", "L1")])
    events = [arr(1, "A", at("07:40:00"))]
    assert rows(compute_results(r, events, [])) == [("A", D("1200.00"))]
    assert status_of(race_report(r, events, []), "B") == "not_arrived"


def test_earliest_entry_across_timers_wins():
    r = race([("A", "L1")])
    events = [arr(1, "A", at("07:45:00"), timer="T2"), arr(1, "A", at("07:40:00"), timer="T1")]
    assert rows(compute_results(r, events, [])) == [("A", D("1200.00"))]


def test_fractional_seconds():
    r = race([("A", "L1")])
    # 6000.5 s -> 120000 * 60 / 6000.5 = 1199.900008.. -> 1199.90
    events = [arr(1, "A", datetime.fromisoformat("2026-06-01T07:40:00.5+00:00"))]
    assert rows(compute_results(r, events, [])) == [("A", D("1199.90"))]


def test_missing_distance_is_not_timed():
    r = race([("A", "L9")], {"L1": 120000})
    events = [arr(1, "A", at("07:40:00"))]
    assert compute_results(r, events, []) == []
    assert status_of(race_report(r, events, []), "A") == "no_distance"


# --------------------------------------------------------------------- rounding/order


def test_rounding_is_exact_half_up():
    # 200001 m / 200 min = 1000.005 exactly -> 1000.01 (float maths gives 1000.00)
    r = race([("A", "L1")], {"L1": 200001})
    events = [arr(1, "A", at("09:20:00"))]
    assert rows(compute_results(r, events, [])) == [("A", D("1000.01"))]


def test_exact_tie_broken_by_ring_ascending():
    r = race([("B", "L1"), ("A", "L2")], {"L1": 120000, "L2": 120000})
    events = [arr(1, "B", at("07:40:00")), arr(1, "A", at("07:40:00"), timer="T2")]
    assert rows(compute_results(r, events, [])) == [("A", D("1200.00")), ("B", D("1200.00"))]


def test_sorted_by_unrounded_speed():
    # A: 120000.1 / 100 = 1200.001 ; B: 120000.4 / 100 = 1200.004 -> both print 1200.00
    # but B is faster, so B first even though "A" < "B".
    r = race([("A", "L1"), ("B", "L2")], {"L1": "120000.1", "L2": "120000.4"})
    events = [arr(1, "A", at("07:40:00")), arr(1, "B", at("07:40:00"), timer="T2")]
    assert rows(compute_results(r, events, [])) == [("B", D("1200.00")), ("A", D("1200.00"))]


# ------------------------------------------------------------------------- clocks


POWER_CUT_EVENTS = [
    arr(1, "X", at("05:00:00")),  # period 0, clock correct
    PowerOn("T1", 2, rc("00:00:00")),  # power cut: clock reset
    arr(3, "A", rc("01:10:00")),  # wrong clock
    # judge: timer says 02:00 when truth is 08:00 -> offset = 2026-06-01T08:00 - 2000-01-01T02:00
    ClockCheck("T1", 4, rc("02:00:00"), at("08:00:00")),
]


def test_power_cut_corrected_by_later_clock_check():
    # A true time = 07:10 -> 70 min -> 120000/70 = 1714.2857.. -> 1714.29
    r = race([("A", "L1")])
    assert rows(compute_results(r, POWER_CUT_EVENTS, [])) == [("A", D("1714.29"))]


def test_results_do_not_depend_on_event_order():
    r = race([("A", "L1")])
    expected = [("A", D("1714.29"))]
    for perm in itertools.permutations(POWER_CUT_EVENTS):
        assert rows(compute_results(r, list(perm), [])) == expected


def test_clock_check_before_arrival_in_same_period_applies():
    r = race([("A", "L1")])
    events = [
        PowerOn("T1", 1, rc("00:00:00")),
        ClockCheck("T1", 2, rc("00:30:00"), at("06:30:00")),  # rc 00:00 == 06:00
        arr(3, "A", rc("01:40:00")),  # -> 07:40 -> 1200.00
    ]
    assert rows(compute_results(r, events, [])) == [("A", D("1200.00"))]


def test_power_cut_without_clock_check_is_pending():
    r = race([("A", "L1")])
    events = [PowerOn("T1", 1, rc("00:00:00")), arr(2, "A", rc("01:10:00"))]
    assert compute_results(r, events, []) == []
    assert status_of(race_report(r, events, []), "A") == "pending_clock_check"


def test_clock_check_from_a_later_period_does_not_apply():
    r = race([("A", "L1")])
    events = [
        PowerOn("T1", 1, rc("00:00:00")),
        arr(2, "A", rc("01:10:00")),  # period 1, never checked
        PowerOn("T1", 3, rc("00:00:00")),  # second power cut
        ClockCheck("T1", 4, rc("00:30:00"), at("09:00:00")),  # resolves period 2 only
    ]
    assert compute_results(r, events, []) == []
    assert status_of(race_report(r, events, []), "A") == "pending_clock_check"


def test_unresolved_earlier_entry_blocks_later_resolved_entry():
    # The bird's real first entry (seq 3) is in an unchecked period and could be after
    # release; using the later, resolved seq 6 would publish a provably wrong speed.
    r = race([("A", "L1")])
    events = [
        ClockCheck("T1", 1, at("05:00:00"), at("05:00:00")),  # period 0, no drift
        PowerOn("T1", 2, rc("00:00:00")),
        arr(3, "A", rc("00:40:00")),  # unresolved, between 05:00 and 07:10
        PowerOn("T1", 4, rc("00:00:00")),  # period 2: rc 00:00 == 07:10
        ClockCheck("T1", 5, rc("00:10:00"), at("07:20:00")),
        arr(6, "A", rc("00:20:00")),  # resolved 07:30
    ]
    assert compute_results(r, events, []) == []
    assert status_of(race_report(r, events, []), "A") == "pending_clock_check"


def test_unresolved_entry_known_to_be_before_release_does_not_block():
    r = race([("A", "L1")])
    events = [
        PowerOn("T1", 1, rc("00:00:00")),
        arr(2, "A", rc("00:05:00")),  # unresolved, but before seq 3 which is 05:00
        PowerOn("T1", 3, rc("00:00:00")),  # period 2: rc 00:00 == 05:00
        ClockCheck("T1", 4, rc("00:30:00"), at("05:30:00")),
        arr(5, "A", rc("02:40:00")),  # 07:40 -> 1200.00
    ]
    assert rows(compute_results(r, events, [])) == [("A", D("1200.00"))]


def test_drift_before_any_power_cut_does_not_change_times():
    r = race([("A", "L1")])
    events = [
        ClockCheck("T1", 1, at("05:00:00"), at("05:10:00")),  # 10 min drift, no power_on
        arr(2, "A", at("07:40:00")),  # spec: clock is correct -> 1200.00
    ]
    assert rows(compute_results(r, events, [])) == [("A", D("1200.00"))]


# -------------------------------------------------------------------------- rings


def test_ring_replaced_maps_new_ring_to_entry_ring():
    r = race([("R-OLD", "L1")])
    events = [arr(1, "R-NEW", at("07:40:00"))]
    swaps = [RingReplaced("R-OLD", "R-NEW")]
    assert rows(compute_results(r, events, swaps)) == [("R-OLD", D("1200.00"))]


def test_ring_replaced_works_in_both_directions():
    r = race([("R-NEW", "L1")])
    events = [arr(1, "R-OLD", at("07:40:00"))]
    swaps = [RingReplaced("R-OLD", "R-NEW")]
    assert rows(compute_results(r, events, swaps)) == [("R-NEW", D("1200.00"))]


def test_ring_replacement_chain():
    r = race([("R1", "L1")])
    events = [arr(1, "R3", at("07:40:00"))]
    swaps = [RingReplaced("R2", "R3"), RingReplaced("R1", "R2")]
    assert rows(compute_results(r, events, swaps)) == [("R1", D("1200.00"))]


def test_forgotten_ring_replacement_leaves_bird_unmatched():
    r = race([("R-OLD", "L1")])
    events = [arr(1, "R-NEW", at("07:40:00"))]
    assert compute_results(r, events, []) == []
    report = race_report(r, events, [])
    assert status_of(report, "R-OLD") == "not_arrived"
    assert report.unmatched_rings == ("R-NEW",)


def test_ring_group_covering_two_entries_is_a_conflict():
    r = race([("A", "L1"), ("B", "L1")])
    events = [arr(1, "Z", at("07:40:00"))]
    swaps = [RingReplaced("A", "Z"), RingReplaced("B", "Z")]
    assert compute_results(r, events, swaps) == []
    report = race_report(r, events, swaps)
    assert status_of(report, "A") == "ring_conflict"
    assert status_of(report, "B") == "ring_conflict"


# ------------------------------------------------------------------------- report


def test_report_explains_clock_correction():
    r = race([("A", "L1")])
    report = race_report(r, POWER_CUT_EVENTS, [])
    bird = report.birds[0]
    assert bird.status == "timed"
    assert bird.speed_m_per_min == D("1714.29")
    assert bird.arrival_true_time == at("07:10:00")
    assert bird.flight_seconds == D(4200)
    assert (bird.timer_id, bird.seq, bird.ring_seen) == ("T1", 3, "A")
    assert bird.clock_offset_seconds == D(int((at("08:00:00") - rc("02:00:00")).total_seconds()))


def test_random_shuffles_give_identical_reports():
    r = race([("A", "L1"), ("B", "L1"), ("C", "L1")])
    events = POWER_CUT_EVENTS + [
        arr(1, "B", at("07:20:00"), timer="T2"),
        PowerOn("T2", 2, rc("00:00:00")),
        arr(3, "C", rc("00:10:00"), timer="T2"),
    ]
    base = race_report(r, events, [])
    rng = random.Random(7)
    for _ in range(50):
        shuffled = events[:]
        rng.shuffle(shuffled)
        assert race_report(r, shuffled, []) == base


@pytest.mark.parametrize("dup", [1, 3])
def test_duplicate_events_in_input_are_harmless(dup):
    r = race([("A", "L1")])
    events = POWER_CUT_EVENTS * dup
    assert rows(compute_results(r, events, [])) == [("A", D("1714.29"))]
