"""Event schemas (spec §5.1).

Each model validates one protocol event, converts to the domain dataclass, and produces a
*normalised payload*: UTC timestamps with fixed precision, plain-string Decimals, sorted
entries. The same payload is stored in Postgres and compared for "identical repeat".
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Any, Literal, Union

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BeforeValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    TypeAdapter,
    field_validator,
)

from pigeon.domain.models import Arrival, ClockCheck, Entry, PowerOn, Race, RingReplaced


def _utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


def _iso_string(value: object) -> object:
    """The protocol sends ISO 8601 strings; pydantic would also take epoch numbers."""
    if not isinstance(value, (str, datetime)):
        raise ValueError("timestamp must be an ISO 8601 string")
    return value


UtcDatetime = Annotated[AwareDatetime, BeforeValidator(_iso_string), AfterValidator(_utc)]
# No NUL: Postgres text/jsonb reject it, which would surface as a 500 instead of a 422.
Name = Annotated[str, Field(min_length=1, pattern=r"^[^\x00]+$")]
Seq = Annotated[StrictInt, Field(ge=0, le=2**63 - 1)]  # fits the bigint column


def fmt_dt(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def fmt_decimal(value: Decimal) -> str:
    """120000, 120000.0 and 1.2E+5 all become '120000'."""
    return format(value.normalize(), "f")


class _Event(BaseModel):
    model_config = ConfigDict(extra="ignore")


class EntryIn(_Event):
    ring: Name
    loft_id: Name


class RaceEvent(_Event):
    type: Literal["race"]
    race_id: Name
    release_at: UtcDatetime
    entries: list[EntryIn] = Field(min_length=1)
    distances_m: dict[Name, Decimal]

    @field_validator("entries")
    @classmethod
    def _unique_rings(cls, entries: list[EntryIn]) -> list[EntryIn]:
        rings = [e.ring for e in entries]
        if len(rings) != len(set(rings)):
            raise ValueError("entries must have unique rings")
        return entries

    @field_validator("distances_m")
    @classmethod
    def _positive(cls, distances: dict[str, Decimal]) -> dict[str, Decimal]:
        for loft, metres in distances.items():
            if not metres.is_finite() or metres <= 0:
                raise ValueError(f"distance for {loft!r} must be > 0")
        return distances

    def payload(self) -> dict[str, Any]:
        return {
            "type": "race",
            "race_id": self.race_id,
            "release_at": fmt_dt(self.release_at),
            "entries": sorted(
                ({"ring": e.ring, "loft_id": e.loft_id} for e in self.entries),
                key=lambda e: e["ring"],
            ),
            "distances_m": {k: fmt_decimal(v) for k, v in sorted(self.distances_m.items())},
        }


class ArrivalEvent(_Event):
    type: Literal["arrival"]
    timer_id: Name
    seq: Seq
    race_id: Name
    ring: Name
    clock: UtcDatetime

    def payload(self) -> dict[str, Any]:
        return {"type": "arrival", "timer_id": self.timer_id, "seq": self.seq,
                "race_id": self.race_id, "ring": self.ring, "clock": fmt_dt(self.clock)}


class PowerOnEvent(_Event):
    type: Literal["power_on"]
    timer_id: Name
    seq: Seq
    clock: UtcDatetime

    def payload(self) -> dict[str, Any]:
        return {"type": "power_on", "timer_id": self.timer_id, "seq": self.seq,
                "clock": fmt_dt(self.clock)}


class ClockCheckEvent(_Event):
    type: Literal["clock_check"]
    timer_id: Name
    seq: Seq
    clock: UtcDatetime
    true_time: UtcDatetime

    def payload(self) -> dict[str, Any]:
        return {"type": "clock_check", "timer_id": self.timer_id, "seq": self.seq,
                "clock": fmt_dt(self.clock), "true_time": fmt_dt(self.true_time)}


class RingReplacedEvent(_Event):
    type: Literal["ring_replaced"]
    old_ring: Name
    new_ring: Name

    def payload(self) -> dict[str, Any]:
        return {"type": "ring_replaced", "old_ring": self.old_ring, "new_ring": self.new_ring}


Event = Annotated[
    Union[RaceEvent, ArrivalEvent, PowerOnEvent, ClockCheckEvent, RingReplacedEvent],
    Field(discriminator="type"),
]
EventAdapter: TypeAdapter[Event] = TypeAdapter(Event)


# ---------------------------------------------------- normalised payload -> domain


def race_from_payload(p: dict[str, Any]) -> Race:
    return Race(
        race_id=p["race_id"],
        release_at=parse_dt(p["release_at"]),
        entries=tuple(Entry(e["ring"], e["loft_id"]) for e in p["entries"]),
        distances_m={k: Decimal(v) for k, v in p["distances_m"].items()},
    )


def timer_event_from_payload(p: dict[str, Any]):
    t = p["type"]
    if t == "arrival":
        return Arrival(p["timer_id"], p["seq"], p["race_id"], p["ring"], parse_dt(p["clock"]))
    if t == "power_on":
        return PowerOn(p["timer_id"], p["seq"], parse_dt(p["clock"]))
    if t == "clock_check":
        return ClockCheck(p["timer_id"], p["seq"], parse_dt(p["clock"]), parse_dt(p["true_time"]))
    raise ValueError(f"not a timer event: {t}")


def ring_swap_from_payload(p: dict[str, Any]) -> RingReplaced:
    return RingReplaced(p["old_ring"], p["new_ring"])


def to_domain(event: Any):
    """Domain dataclass for any validated event (round-trips through the stored form)."""
    p = event.payload()
    if p["type"] == "race":
        return race_from_payload(p)
    if p["type"] == "ring_replaced":
        return ring_swap_from_payload(p)
    return timer_event_from_payload(p)
