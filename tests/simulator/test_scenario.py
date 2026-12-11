"""Generator tests: determinism, chaos coverage, expected results sorted and rounded."""

import json
from decimal import ROUND_HALF_UP, Decimal

import pytest

from pigeon.simulator.scenario import DEFAULT_SEED, build_season, speed_m_per_min

CHAOS_KINDS = [
    "pre_release_entry", "repeat_entry", "visitor_entry", "unentered_bird_arrival", "lost_bird",
    "power_cut", "second_power_cut", "clock_check_late", "clock_check_very_late", "clock_check_never",
    "period0_clock_check", "ring_swap_before_race", "ring_swap_late", "ring_swap_never", "ring_swap_chain",
    "arrival_before_race", "burst", "duplicate_delivery", "timer_id_differs_from_loft_id",
    "absent_lost", "absent_ring_swap_never", "absent_clock_unresolved",
    "timed_after_late_clock_check", "timed_after_early_ring_swap", "timed_after_late_ring_swap",
    "timed_after_chain_ring_swap",
]


@pytest.fixture(scope="module")
def season():
    return build_season(DEFAULT_SEED)


def test_same_seed_is_byte_identical(season):
    again = build_season(DEFAULT_SEED)
    assert again.events_json() == season.events_json()
    assert again.delivery_json() == season.delivery_json()
    assert again.expected == season.expected


def test_different_seed_differs(season):
    assert build_season(7).events_json() != season.events_json()


@pytest.mark.parametrize("kind", CHAOS_KINDS)
def test_every_chaos_kind_present(season, kind):
    assert season.chaos.get(kind, 0) > 0, season.chaos


def test_club_shape(season):
    races = [e for e in season.events if e["type"] == "race"]
    assert len(races) == 6
    lofts = {en["loft_id"] for e in races for en in e["entries"]}
    assert len(lofts) == 8
    km = {round(min(e["distances_m"].values()) / 1000) for e in races}
    assert len(km) > 3  # different release points
    assert all(80_000 <= d <= 400_000 for e in races for d in e["distances_m"].values())
    timers = {e["timer_id"] for e in season.events if "timer_id" in e}
    assert len(timers) == 8 and not (timers & lofts)


def test_seq_unique_and_increasing_per_timer(season):
    by_timer = {}
    for e in season.events:
        if "timer_id" in e:
            by_timer.setdefault(e["timer_id"], []).append(e["seq"])
    for seqs in by_timer.values():
        assert seqs == list(range(1, len(seqs) + 1))


def test_clock_after_power_cut_counts_from_2000(season):
    power_ons = [e for e in season.events if e["type"] == "power_on"]
    assert power_ons and all(e["clock"] == "2000-01-01T00:00:00Z" for e in power_ons)
    for e in season.events:
        if e["type"] == "clock_check" and e["clock"].startswith("2000-"):
            assert e["true_time"].startswith("2026-")


def test_delivery_is_events_plus_identical_duplicates(season):
    assert {json.dumps(d, sort_keys=True) for d in season.delivery} == {json.dumps(e, sort_keys=True) for e in season.events}
    assert len(season.delivery) == len(season.events) + season.chaos["duplicate_delivery"]


def test_never_sent_swaps_and_checks_are_not_events(season):
    swaps = [e for e in season.events if e["type"] == "ring_replaced"]
    assert len(swaps) == 4  # early, late, chain x2 (two "never" swaps are not sent)
    checks_with_true_time = [e for e in season.events if e["type"] == "clock_check" and e["clock"].startswith("2000-")]
    assert len(checks_with_true_time) == season.chaos["power_cut"] - season.chaos["clock_check_never"]


def test_expected_sorted_rounded_and_consistent(season):
    entries = {e["race_id"]: {en["ring"] for en in e["entries"]} for e in season.events if e["type"] == "race"}
    assert set(season.expected) == set(entries)
    for race_id, rows in season.expected.items():
        assert rows, race_id
        rings = [r["ring"] for r in rows]
        assert len(set(rings)) == len(rings) and set(rings) <= entries[race_id]
        assert not set(rings) & set(season.absent[race_id])
        assert set(rings) | set(season.absent[race_id]) == entries[race_id]
        speeds = [r["speed_m_per_min"] for r in rows]
        assert all(isinstance(s, Decimal) and s == s.quantize(Decimal("0.01")) for s in speeds)
        assert speeds == sorted(speeds, reverse=True)
        assert all(Decimal(850) < s < Decimal(1750) for s in speeds)
        for a, b in zip(rows, rows[1:]):  # equal rounded speeds fall back to ring order
            if a["speed_m_per_min"] == b["speed_m_per_min"]:
                assert a["ring"] < b["ring"]


def test_absent_reasons_match_the_designed_chaos(season):
    reasons = {v for d in season.absent.values() for v in d.values()}
    assert reasons == {"lost", "ring_swap_never", "clock_unresolved"}


def test_speed_rounding_half_up_exact():
    assert speed_m_per_min(1000, 48_000) == Decimal("1250.00")
    assert speed_m_per_min(1, 480_000) == Decimal("0.13")  # exactly 0.125 -> half up
