"""Oracle cases for the timer audit and season stats (docs/spec.md §3.5, §3.6).
Hand-written by the orchestrator before implementation. Do not edit expectations."""

from decimal import Decimal as D

from pigeon.domain.audit import timer_audit
from pigeon.domain.models import ClockCheck, PowerOn, RingReplaced
from pigeon.domain.season import season_stats

from .test_results_oracle import arr, at, race, rc


def kinds(audit):
    return sorted(a.kind for a in audit.anomalies)


def audit_for(timer_id, events, races=(), swaps=()):
    return next(a for a in timer_audit(events, races, swaps) if a.timer_id == timer_id)


def test_clean_timer_has_no_anomalies():
    events = [
        arr(1, "A", at("07:40:00")),
        PowerOn("T1", 2, rc("00:00:00")),
        ClockCheck("T1", 3, rc("00:10:00"), at("08:10:00")),
        arr(4, "B", rc("00:20:00")),
    ]
    a = audit_for("T1", events, [race([("A", "L1"), ("B", "L1")])])
    assert a.events == 4
    assert a.power_cuts == 1
    assert [(c.seq, c.period) for c in a.clock_checks] == [(3, 1)]
    assert a.anomalies == ()


def test_drift_without_power_cut_is_flagged():
    a = audit_for("T1", [ClockCheck("T1", 1, at("05:00:00"), at("05:10:00"))])
    assert kinds(a) == ["drift_without_power_cut"]
    assert a.clock_checks[0].drift_seconds == D(600)
    assert a.clock_checks[0].period == 0


def test_unresolved_period_is_flagged():
    a = audit_for("T1", [PowerOn("T1", 1, rc("00:00:00")), arr(2, "A", rc("01:00:00"))])
    assert kinds(a) == ["unresolved_period"]


def test_clock_going_backwards_is_flagged():
    a = audit_for("T1", [arr(1, "A", at("07:00:00")), arr(2, "B", at("06:00:00"))])
    assert kinds(a) == ["clock_went_backwards"]


def test_inconsistent_clock_checks_are_flagged():
    events = [
        PowerOn("T1", 1, rc("00:00:00")),
        ClockCheck("T1", 2, rc("00:10:00"), at("06:10:00")),
        ClockCheck("T1", 3, rc("00:20:00"), at("06:25:00")),  # 5 min off from seq 2
    ]
    assert kinds(audit_for("T1", events)) == ["inconsistent_clock_checks"]


def test_implausible_speed_is_flagged_on_the_timer_that_recorded_it():
    r = race([("A", "L1")])
    events = [arr(1, "A", at("06:30:00"))]  # 120000 / 30 min = 4000 m/min
    assert kinds(audit_for("T1", events, [r])) == ["implausible_speed"]


def test_audit_lists_every_timer_sorted():
    events = [arr(1, "A", at("07:40:00"), timer="T2"), arr(1, "A", at("07:40:00"), timer="T1")]
    assert [a.timer_id for a in timer_audit(events, [], [])] == ["T1", "T2"]


def test_season_stats_reliability_and_speed():
    r1 = race([("A", "L1"), ("B", "L1"), ("C1", "L1")], race_id="R1")
    r2 = race([("A", "L1"), ("B", "L1"), ("C2", "L1")], race_id="R2")
    events = [
        arr(1, "A", at("07:40:00")),  # R1: 1200.00
        arr(2, "B", at("07:30:00")),  # R1: 120000/90 = 1333.33
        arr(3, "C1", at("07:40:00")),  # R1: 1200.00
        arr(4, "B", at("07:20:00"), race_id="R2"),  # R2: 1500.00 ; A lost in R2
        PowerOn("T1", 5, rc("00:00:00")),
        arr(6, "C2", rc("01:00:00"), race_id="R2"),  # R2: pending (no clock check)
    ]
    swaps = [RingReplaced("C1", "C2")]
    stats = {s.rings: s for s in season_stats([r2, r1], events, swaps)}

    a = stats[("A",)]
    assert (a.races_entered, a.races_timed, a.races_pending, a.races_lost) == (2, 1, 0, 1)
    assert a.return_rate == D("0.5")
    assert a.best_speed == D("1200.00")

    b = stats[("B",)]
    assert (b.races_timed, b.races_lost) == (2, 0)
    assert b.return_rate == D(1)
    assert b.best_speed == D("1500.00")
    assert b.avg_speed == D("1416.67")

    c = stats[("C1", "C2")]  # one bird across a ring replacement
    assert (c.races_entered, c.races_timed, c.races_pending, c.races_lost) == (2, 1, 1, 0)
    assert c.return_rate == D(1)  # pending races don't count against reliability
