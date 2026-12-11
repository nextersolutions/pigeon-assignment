"""Sender and verifier against httpx.MockTransport (no real API needed)."""

from decimal import Decimal

import httpx
import pytest

from pigeon.simulator.sender import ConflictError, SendError, send_events
from pigeon.simulator.verify import verify

EV = {"type": "power_on", "timer_id": "TMR-A", "seq": 1, "clock": "2000-01-01T00:00:00Z"}


def client(handler):
    return httpx.Client(base_url="http://t", transport=httpx.MockTransport(handler))


def test_retries_5xx_and_connection_errors_then_succeeds():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("down")
        if len(calls) == 2:
            return httpx.Response(503)
        return httpx.Response(200, json={"status": "duplicate"})

    sleeps = []
    stats = send_events("http://t", [EV], client=client(handler), sleep=sleeps.append)
    assert (stats.accepted, stats.duplicates, stats.retries) == (1, 1, 2)
    assert sleeps == [0.5, 1.0]


def test_conflict_is_hard_error():
    with pytest.raises(ConflictError):
        send_events("http://t", [EV], client=client(lambda r: httpx.Response(409)), sleep=lambda s: None)


def test_gives_up_after_max_attempts():
    with pytest.raises(SendError):
        send_events("http://t", [EV], client=client(lambda r: httpx.Response(500)), max_attempts=3, sleep=lambda s: None)


def serve(body_by_race):
    def handler(req):
        race = req.url.path.split("/")[2]
        return httpx.Response(200, text=body_by_race[race])
    return handler


EXPECTED = {"R1": [{"ring": "A", "speed_m_per_min": Decimal("1250.50")}, {"ring": "B", "speed_m_per_min": Decimal("1000.00")}]}


def test_verify_ok_and_mismatches():
    ok = '[{"ring":"A","speed_m_per_min":1250.5},{"ring":"B","speed_m_per_min":1000.0}]'
    assert verify("http://t", EXPECTED, client=client(serve({"R1": ok}))).ok
    wrong_speed = '[{"ring":"A","speed_m_per_min":1250.51},{"ring":"B","speed_m_per_min":1000.0}]'
    rep = verify("http://t", EXPECTED, client=client(serve({"R1": wrong_speed})))
    assert not rep.ok and "wrong speed" in rep.summary()
    swapped = '[{"ring":"B","speed_m_per_min":1000.0},{"ring":"A","speed_m_per_min":1250.5}]'
    assert "different order" in verify("http://t", EXPECTED, client=client(serve({"R1": swapped}))).summary()
    missing = '[{"ring":"A","speed_m_per_min":1250.5}]'
    assert "missing ['B']" in verify("http://t", EXPECTED, client=client(serve({"R1": missing}))).summary()
