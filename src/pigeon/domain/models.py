"""Domain types. Inputs mirror the protocol events; outputs are what the API exposes.

Written by the orchestrator as the fixed contract between agents. See docs/spec.md §4.
All datetimes are timezone-aware UTC; all distances/speeds are Decimal.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal, Mapping, Union

# ---------------------------------------------------------------- inputs


@dataclass(frozen=True)
class Entry:
    ring: str
    loft_id: str


@dataclass(frozen=True)
class Race:
    race_id: str
    release_at: datetime
    entries: tuple[Entry, ...]
    distances_m: Mapping[str, Decimal] = field(hash=False)


@dataclass(frozen=True)
class Arrival:
    timer_id: str
    seq: int
    race_id: str
    ring: str
    clock: datetime


@dataclass(frozen=True)
class PowerOn:
    timer_id: str
    seq: int
    clock: datetime


@dataclass(frozen=True)
class ClockCheck:
    timer_id: str
    seq: int
    clock: datetime
    true_time: datetime


@dataclass(frozen=True)
class RingReplaced:
    old_ring: str
    new_ring: str


TimerEvent = Union[Arrival, PowerOn, ClockCheck]

# ---------------------------------------------------------------- outputs

BirdStatus = Literal["timed", "pending_clock_check", "not_arrived", "ring_conflict", "no_distance"]


@dataclass(frozen=True)
class ResultRow:
    ring: str
    speed_m_per_min: Decimal  # rounded half-up to 0.01


@dataclass(frozen=True)
class BirdReport:
    ring: str  # as written in entries
    loft_id: str
    status: BirdStatus
    distance_m: Decimal | None = None
    speed_m_per_min: Decimal | None = None  # rounded, only when timed
    arrival_true_time: datetime | None = None
    flight_seconds: Decimal | None = None
    timer_id: str | None = None  # where the first entry was recorded
    seq: int | None = None
    ring_seen: str | None = None  # ring as read by the timer (may differ after a swap)
    clock_offset_seconds: Decimal | None = None  # correction applied to the timer clock
    note: str | None = None  # human-readable explanation for non-timed statuses


@dataclass(frozen=True)
class RaceReport:
    race_id: str
    release_at: datetime
    birds: tuple[BirdReport, ...]  # same order as results for timed birds, then the rest by ring
    unmatched_rings: tuple[str, ...]  # rings seen for this race that match no entry (sorted)


AnomalyKind = Literal[
    "drift_without_power_cut",
    "inconsistent_clock_checks",
    "unresolved_period",
    "clock_went_backwards",
    "implausible_speed",
    "seq_conflict",
]


@dataclass(frozen=True)
class Anomaly:
    kind: AnomalyKind
    seq: int | None
    detail: str


@dataclass(frozen=True)
class ClockCheckSummary:
    seq: int
    period: int
    drift_seconds: Decimal


@dataclass(frozen=True)
class TimerAudit:
    timer_id: str
    events: int
    power_cuts: int
    clock_checks: tuple[ClockCheckSummary, ...]
    anomalies: tuple[Anomaly, ...]


@dataclass(frozen=True)
class BirdSeason:
    rings: tuple[str, ...]
    races_entered: int
    races_timed: int
    races_pending: int
    races_lost: int
    return_rate: Decimal | None
    best_speed: Decimal | None
    avg_speed: Decimal | None
