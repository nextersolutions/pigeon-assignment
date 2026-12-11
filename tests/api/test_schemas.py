"""DB-free tests of validation and normalisation."""

from datetime import timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from pigeon.api.main import to_json
from pigeon.api.schemas import EventAdapter, to_domain
from pigeon.domain.models import BirdReport, Race


def race(**over):
    base = {"type": "race", "race_id": "R1", "release_at": "2026-06-01T07:00:00Z",
            "entries": [{"ring": "A", "loft_id": "L1"}, {"ring": "B", "loft_id": "L2"}],
            "distances_m": {"L1": 120000, "L2": "90000.5"}}
    base.update(over)
    return base


def test_race_normalises_to_utc_and_decimals():
    a = EventAdapter.validate_python(race())
    b = EventAdapter.validate_python(race(
        release_at="2026-06-01T09:00:00+02:00",
        entries=[{"ring": "B", "loft_id": "L2"}, {"ring": "A", "loft_id": "L1"}],
        distances_m={"L2": 90000.5, "L1": 120000.0}))
    assert a.release_at.utcoffset().total_seconds() == 0
    assert a.payload() == b.payload()
    assert a.payload()["distances_m"] == {"L1": "120000", "L2": "90000.5"}


def test_extra_fields_ignored_and_domain_conversion():
    ev = EventAdapter.validate_python(race(surprise=1))
    r = to_domain(ev)
    assert isinstance(r, Race)
    assert r.release_at.tzinfo == timezone.utc
    assert r.distances_m["L1"] == Decimal(120000)
    assert "surprise" not in ev.payload()


def test_timer_events_convert():
    arr = EventAdapter.validate_python({"type": "arrival", "timer_id": "T", "seq": 3,
                                        "race_id": "R1", "ring": "A",
                                        "clock": "2026-06-01T09:10:00+02:00"})
    assert to_domain(arr).clock.isoformat() == "2026-06-01T07:10:00+00:00"
    swap = EventAdapter.validate_python({"type": "ring_replaced", "old_ring": "A", "new_ring": "A2"})
    assert (to_domain(swap).old_ring, to_domain(swap).new_ring) == ("A", "A2")


@pytest.mark.parametrize("bad", [
    race(release_at="2026-06-01T07:00:00"),  # naive
    race(entries=[]),
    race(entries=[{"ring": "A", "loft_id": "L1"}, {"ring": "A", "loft_id": "L2"}]),
    race(distances_m={"L1": 0}),
    race(distances_m={"L1": -5}),
    race(distances_m={"L1": "NaN"}),
    race(race_id=None),
    {"type": "nope"},
    {"timer_id": "T", "seq": 1, "clock": "2026-06-01T07:00:00Z"},  # no type
    {"type": "power_on", "timer_id": "T", "seq": -1, "clock": "2026-06-01T07:00:00Z"},
    {"type": "power_on", "timer_id": "T", "seq": "1", "clock": "2026-06-01T07:00:00Z"},
    {"type": "power_on", "timer_id": "T", "seq": 1.5, "clock": "2026-06-01T07:00:00Z"},
    {"type": "clock_check", "timer_id": "T", "seq": 1, "clock": "2026-06-01T07:00:00Z"},
])
def test_invalid_payloads_rejected(bad):
    with pytest.raises(ValidationError):
        EventAdapter.validate_python(bad)


def test_decimal_becomes_json_number_at_the_edge():
    out = to_json(BirdReport("A", "L1", "timed", speed_m_per_min=Decimal("1714.29"),
                             distance_m=Decimal("120000")))
    assert out["speed_m_per_min"] == 1714.29 and isinstance(out["speed_m_per_min"], float)


# --- reviewer findings (orchestrator): these used to pass validation and fail later


def arrival(**over):
    base = {"type": "arrival", "timer_id": "T1", "seq": 1, "race_id": "R1", "ring": "A",
            "clock": "2026-06-01T07:40:00Z"}
    base.update(over)
    return base


@pytest.mark.parametrize("bad", [
    {"seq": 2**63},            # does not fit bigint -> was a 500 from Postgres
    {"ring": "A\x00B"},        # NUL rejected by Postgres text -> was a 500
    {"clock": 1780000000},     # epoch number is not ISO 8601
])
def test_rejected_at_validation_not_in_the_database(bad):
    with pytest.raises(ValidationError):
        EventAdapter.validate_python(arrival(**bad))


def test_largest_bigint_seq_is_accepted():
    assert EventAdapter.validate_python(arrival(seq=2**63 - 1)).seq == 2**63 - 1
