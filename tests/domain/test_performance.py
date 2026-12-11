"""Reviewer finding: unresolved-time bounds were O(n^2) per timer. A long unchecked power-cut
period with many repeat entries must still compute quickly. Written by the orchestrator."""

import time
from datetime import timedelta

from pigeon.domain.models import PowerOn
from pigeon.domain.results import compute_results

from .test_results_oracle import arr, race, rc


def test_long_unchecked_period_is_linear():
    n = 20_000
    events = [PowerOn("T1", 0, rc("00:00:00"))]
    events += [arr(i, f"B{i % 300}", rc("00:00:00") + timedelta(seconds=i)) for i in range(1, n)]
    r = race([(f"B{i}", "L1") for i in range(300)])
    start = time.perf_counter()
    assert compute_results(r, events, []) == []  # all pending: no clock check
    assert time.perf_counter() - start < 3  # was minutes before the fix
