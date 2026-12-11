"""Reviewer finding: unresolved-time bounds were O(n^2) per timer. A long unchecked power-cut
period with many repeat entries must scale linearly. Written by the orchestrator.

Checks the growth ratio, not wall-clock time, so it holds on slow CI and under arm64 emulation:
4x the events must cost < 8x the time (linear ~4x, the old quadratic code ~16x)."""

import time
from datetime import timedelta

from pigeon.domain.models import PowerOn
from pigeon.domain.results import compute_results

from .test_results_oracle import arr, race, rc

RACE = race([(f"B{i}", "L1") for i in range(300)])


def run(n: int) -> float:
    events = [PowerOn("T1", 0, rc("00:00:00"))]
    events += [arr(i, f"B{i % 300}", rc("00:00:00") + timedelta(seconds=i)) for i in range(1, n)]
    start = time.perf_counter()
    assert compute_results(RACE, events, []) == []  # all pending: no clock check
    return time.perf_counter() - start


def test_long_unchecked_period_scales_linearly():
    run(2_000)  # warm-up
    small = min(run(5_000) for _ in range(2))
    large = min(run(20_000) for _ in range(2))
    assert large < 8 * small, f"5k events: {small:.3f}s, 20k events: {large:.3f}s"
