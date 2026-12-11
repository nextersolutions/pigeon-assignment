"""Integration tests: FastAPI TestClient against real Postgres (skipped without TEST_DATABASE_URL)."""

from concurrent.futures import ThreadPoolExecutor

import pytest

RELEASE = "2026-06-01T07:00:00Z"


def race(race_id="R1", **over):
    base = {"type": "race", "race_id": race_id, "release_at": RELEASE,
            "entries": [{"ring": "A", "loft_id": "L1"}],
            "distances_m": {"L1": 60000}}
    base.update(over)
    return base


def arrival(seq, clock, ring="A", timer="T1", race_id="R1"):
    return {"type": "arrival", "timer_id": timer, "seq": seq, "race_id": race_id,
            "ring": ring, "clock": clock}


def power_on(seq, clock, timer="T1"):
    return {"type": "power_on", "timer_id": timer, "seq": seq, "clock": clock}


def clock_check(seq, clock, true_time, timer="T1"):
    return {"type": "clock_check", "timer_id": timer, "seq": seq, "clock": clock,
            "true_time": true_time}


def post(client, event, expect=200):
    r = client.post("/events", json=event)
    assert r.status_code == expect, r.text
    return r.json()


def results(client, race_id="R1"):
    r = client.get(f"/races/{race_id}/results")
    assert r.status_code == 200
    return r.json()


def status_of(client, ring="A", race_id="R1"):
    birds = client.get(f"/races/{race_id}/report").json()["birds"]
    return next(b for b in birds if b["ring"] == ring)["status"]


# ------------------------------------------------------------ ingestion


def test_health_and_docs(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/docs").status_code == 200


def test_timer_event_accept_duplicate_conflict(client):
    ev = arrival(1, "2026-06-01T08:00:00Z")
    assert post(client, ev) == {"status": "accepted"}
    assert post(client, ev) == {"status": "duplicate"}
    assert post(client, arrival(1, "2026-06-01T07:30:00Z"), expect=409)["status"] == "conflict"
    # same key but another type is also a conflict
    post(client, power_on(1, "2026-06-01T08:00:00Z"), expect=409)
    post(client, race())
    assert results(client) == [{"ring": "A", "speed_m_per_min": 1000.0}]  # first one stays


def test_race_accept_duplicate_conflict(client):
    assert post(client, race())["status"] == "accepted"
    assert post(client, race())["status"] == "duplicate"
    post(client, race(release_at="2026-06-01T06:00:00Z"), expect=409)
    post(client, race(distances_m={"L1": 1}), expect=409)
    assert client.get("/races").json() == [
        {"race_id": "R1", "release_at": RELEASE, "entries": 1}]


def test_ring_replaced_duplicate(client):
    ev = {"type": "ring_replaced", "old_ring": "A", "new_ring": "A2"}
    assert post(client, ev)["status"] == "accepted"
    assert post(client, ev)["status"] == "duplicate"


def test_timezone_and_number_format_duplicates(client):
    post(client, race(distances_m={"L1": 120000}))
    again = race(release_at="2026-06-01T09:00:00+02:00", distances_m={"L1": 120000.0})
    assert post(client, again)["status"] == "duplicate"
    post(client, arrival(1, "2026-06-01T08:00:00Z"))
    assert post(client, arrival(1, "2026-06-01T10:00:00+02:00"))["status"] == "duplicate"
    assert post(client, arrival(1, "2026-06-01T08:00:00.000000Z"))["status"] == "duplicate"


@pytest.mark.parametrize("bad", [
    {"type": "arrival", "timer_id": "T1", "seq": 1, "race_id": "R1", "ring": "A",
     "clock": "2026-06-01T08:00:00"},  # naive
    {"type": "arrival", "timer_id": "T1", "seq": 1, "race_id": "R1", "ring": "A"},  # missing
    {"type": "power_on", "timer_id": "T1", "seq": -1, "clock": "2026-06-01T08:00:00Z"},
    {"type": "mystery"},
    race(entries=[]),
    race(entries=[{"ring": "A", "loft_id": "L1"}, {"ring": "A", "loft_id": "L1"}]),
    race(distances_m={"L1": 0}),
])
def test_invalid_events_422(client, bad):
    assert client.post("/events", json=bad).status_code == 422


def test_non_json_body_422(client):
    r = client.post("/events", content=b"not json", headers={"content-type": "application/json"})
    assert r.status_code == 422


def test_extra_fields_ignored(client):
    assert post(client, race(colour="blue"))["status"] == "accepted"
    assert post(client, race())["status"] == "duplicate"


def test_concurrent_duplicate_posts_are_safe(client):
    ev = arrival(1, "2026-06-01T08:00:00Z")
    with ThreadPoolExecutor(8) as pool:
        outcomes = list(pool.map(lambda _: client.post("/events", json=ev).json()["status"],
                                 range(16)))
    assert outcomes.count("accepted") == 1
    assert outcomes.count("duplicate") == 15


# -------------------------------------------------------------- results


def test_results_number_two_decimals_and_order(client):
    post(client, race(entries=[{"ring": "A", "loft_id": "L1"}, {"ring": "B", "loft_id": "L2"}],
                      distances_m={"L1": 60000, "L2": 120000}))
    post(client, arrival(1, "2026-06-01T08:00:00Z", ring="A"))  # 60 min -> 1000
    post(client, arrival(2, "2026-06-01T11:00:00+02:00", ring="B", timer="T2"))  # 120 min -> 1000
    post(client, arrival(2, "2026-06-01T09:07:00Z", ring="A"))  # later repeat, ignored
    rows = results(client)
    assert [r["ring"] for r in rows] == ["A", "B"]  # tie -> ring ascending
    assert all(isinstance(r["speed_m_per_min"], float) for r in rows)
    post(client, race("R2", distances_m={"L1": 120000}))
    post(client, arrival(4, "2026-06-01T08:10:00Z", race_id="R2"))  # 70 min
    assert results(client, "R2") == [{"ring": "A", "speed_m_per_min": 1714.29}]


def test_arrival_before_race_event(client):
    post(client, arrival(1, "2026-06-01T08:00:00Z"))
    assert client.get("/races/R1/results").status_code == 404
    post(client, race())
    assert results(client) == [{"ring": "A", "speed_m_per_min": 1000.0}]


def test_out_of_order_delivery_same_result(client):
    events = [race(), arrival(2, "2026-06-01T08:00:00Z"), arrival(1, "2026-06-01T06:00:00Z"),
              arrival(3, "2026-06-01T09:00:00Z")]
    for ev in reversed(events):
        post(client, ev)
    assert results(client) == [{"ring": "A", "speed_m_per_min": 1000.0}]


def test_late_power_on_makes_bird_pending_then_corrected(client):
    post(client, race())
    post(client, arrival(1, "2026-06-01T07:10:00Z"))
    assert results(client) == [{"ring": "A", "speed_m_per_min": 6000.0}]
    # the power_on (lower seq) was delayed: the arrival now sits in an unchecked period
    post(client, power_on(0, "2026-06-01T00:00:00Z"))
    assert results(client) == []
    assert status_of(client) == "pending_clock_check"
    # judge checks the clock later: offset 7h -> true arrival 14:10, 430 min flight
    post(client, clock_check(2, "2026-06-01T00:30:00Z", "2026-06-01T07:30:00Z"))
    assert results(client) == [{"ring": "A", "speed_m_per_min": 139.53}]
    assert status_of(client) == "timed"


def test_late_ring_replaced(client):
    post(client, race())
    post(client, arrival(1, "2026-06-01T08:00:00Z", ring="A-NEW"))
    assert results(client) == []
    assert status_of(client) == "not_arrived"
    assert client.get("/races/R1/report").json()["unmatched_rings"] == ["A-NEW"]
    post(client, {"type": "ring_replaced", "old_ring": "A", "new_ring": "A-NEW"})
    assert results(client) == [{"ring": "A", "speed_m_per_min": 1000.0}]


# ------------------------------------------------------------ read APIs


def test_unknown_race_404(client):
    assert client.get("/races/nope/results").status_code == 404
    assert client.get("/races/nope/report").status_code == 404


def test_report_audit_and_season(client):
    post(client, race())
    post(client, arrival(1, "2026-06-01T08:00:00Z"))
    post(client, clock_check(2, "2026-06-01T08:05:00Z", "2026-06-01T08:00:00Z"))  # drift, period 0
    report = client.get("/races/R1/report").json()
    assert report["birds"][0]["status"] == "timed"
    assert report["birds"][0]["speed_m_per_min"] == 1000.0
    audit = client.get("/timers/audit").json()
    assert audit[0]["timer_id"] == "T1" and audit[0]["events"] == 2
    assert [a["kind"] for a in audit[0]["anomalies"]] == ["drift_without_power_cut"]
    season = client.get("/season/birds").json()
    assert season[0]["rings"] == ["A"] and season[0]["races_timed"] == 1


def test_seq_conflict_in_audit(client):
    post(client, arrival(1, "2026-06-01T08:00:00Z"))
    post(client, arrival(1, "2026-06-01T08:30:00Z"), expect=409)
    post(client, arrival(1, "2026-06-01T08:40:00Z"), expect=409)
    anomalies = client.get("/timers/audit").json()[0]["anomalies"]
    assert [(a["kind"], a["seq"]) for a in anomalies] == [("seq_conflict", 1)]


def test_persistence_across_app_instances(make_client):
    first = make_client()
    post(first, race())
    post(first, arrival(1, "2026-06-01T08:00:00Z"))
    second = make_client()
    assert results(second) == [{"ring": "A", "speed_m_per_min": 1000.0}]
    assert post(second, arrival(1, "2026-06-01T08:00:00Z"))["status"] == "duplicate"
