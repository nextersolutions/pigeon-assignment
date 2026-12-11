"""Deterministic season generator and ground-truth oracle.

``build_season(seed)`` invents a club (8 lofts, one timer each, 6 weekly races),
generates every timer/club event from *true* times, and works out the expected
results from that truth.  It never imports ``pigeon.domain``.

Everything here is a pure function of the seed: ``random.Random`` instances only,
no wall clock.  All instants are integer milliseconds since the Unix epoch, so
flight times and speeds are exact; speeds are ``Decimal`` until JSON output.

Chaos plan (fixed, so every kind is present for any seed; see ``CUT_PLAN`` and
``SWAP_PLAN``).  Only one kind of trouble is put on a given bird in a given race,
so the expected outcome is unambiguous:

* A power cut ("mid") lands between two first entries of a race.  Birds whose first
  post-release entry is after the cut are timed only if a clock_check was ever sent
  for that period.  Period 0 is never touched by a cut that is "never" checked
  *and* followed by more entries of the same race, except in the intended place.
* "never" cuts: loft 5 in race 2 (then a second cut, checked, between races 2 and 3,
  so later races resolve) and loft 0 in race 5 (last race).  Birds whose first entry
  falls in that unchecked period are absent; birds that entered before the cut and
  repeat entries after it are unaffected (the repeat's lower bound is the earlier
  entry itself).
* Ring swaps: the bird is entered under its old ring and the timer reads the new one.
  early = sent before the race event, late = days after the race, never = absent,
  chain = A->B early then B->C late.  After the race the bird is entered under its
  newest ring, so a missing swap costs exactly one race.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, localcontext
from fractions import Fraction

DEFAULT_SEED = 2026
N_LOFTS = 8
N_RACES = 6

SEC = 1000
MIN = 60 * SEC
HOUR = 60 * MIN
DAY = 24 * HOUR
MIN_SPACING = 30 * SEC  # a timer cannot log two entries closer than this

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _ms(*args: int) -> int:
    return int((datetime(*args, tzinfo=timezone.utc) - _EPOCH).total_seconds()) * SEC


FIRST_RELEASE_MS = _ms(2026, 5, 9, 7, 0, 0)  # a Saturday morning, then weekly
CLOCK_RESET_MS = _ms(2000, 1, 1, 0, 0, 0)  # what a timer shows when power returns

# loft index -> [(race index, "mid" | "after", check mode)]
# check mode: normal | late (hours) | very_late (days) | never
CUT_PLAN: dict[int, list[tuple[int, str, str]]] = {
    2: [(1, "mid", "late"), (3, "mid", "normal")],
    5: [(2, "mid", "never"), (2, "after", "normal")],
    7: [(3, "mid", "very_late")],
    3: [(4, "mid", "normal")],
    0: [(5, "mid", "never")],
}
# race index -> ring swap behaviour for one bird entered in that race
SWAP_PLAN: dict[int, str] = {1: "early", 2: "late", 3: "never", 4: "chain", 5: "never"}
LATE_RACE_EVENT = {2, 4}  # race event delivered after the first arrivals
PERIOD0_CHECK_LOFTS = (1, 4)  # harmless clock_check with zero drift, after race 0


def iso(ms: int) -> str:
    """``2026-05-09T07:00:00Z``, with ``.mmm`` only when the millisecond part is non-zero."""
    dt = _EPOCH + timedelta(milliseconds=ms)
    frac = ms % SEC
    base = dt.strftime("%Y-%m-%dT%H:%M:%S")
    return f"{base}.{frac:03d}Z" if frac else f"{base}Z"


def speed_m_per_min(distance_m: int, flight_ms: int) -> Decimal:
    """Exact speed rounded half-up to 0.01: distance * 60000 / flight_ms."""
    with localcontext() as ctx:
        ctx.prec = 60
        return (Decimal(distance_m) * 60000 / Decimal(flight_ms)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )


@dataclass
class Season:
    seed: int
    events: list[dict]  # canonical order: races, ring swaps, then each timer's events by seq
    delivery: list[dict]  # what actually goes over the wire: shuffled, delayed, duplicated
    expected: dict[str, list[dict]]  # race_id -> [{"ring", "speed_m_per_min": Decimal}]
    chaos: dict[str, int] = field(default_factory=dict)
    absent: dict[str, dict[str, str]] = field(default_factory=dict)  # race_id -> ring -> reason

    def events_json(self) -> str:
        return json.dumps(self.events, sort_keys=True, separators=(",", ":"))

    def delivery_json(self) -> str:
        return json.dumps(self.delivery, sort_keys=True, separators=(",", ":"))


@dataclass
class _Bird:
    idx: int
    loft: int
    ring: str  # newest ring
    base10: int  # typical speed in tenths of m/min


@dataclass
class _Item:  # one arrival recorded by a timer
    t: int
    timer: str
    race: int
    ring: str
    kind: str  # first | repeat | pre | visitor | visitor_repeat
    entered: bool = True


@dataclass
class _Cut:
    timer: str
    race: int
    power_on_t: int
    check_t: int | None
    mode: str


def build_season(seed: int = DEFAULT_SEED) -> Season:
    rng = random.Random(f"pigeon-truth-{seed}")
    lofts = [f"L{i + 1:02d}" for i in range(N_LOFTS)]
    letters = list("ABCDEFGH")
    rng.shuffle(letters)
    timers = [f"TMR-{letters[i]}" for i in range(N_LOFTS)]  # never equal to a loft id

    birds: list[_Bird] = []
    for li in range(N_LOFTS):
        for _ in range(rng.randint(3, 5)):
            birds.append(_Bird(len(birds), li, f"UA-26-{len(birds) + 1:04d}", rng.randint(10500, 15500)))

    releases = [FIRST_RELEASE_MS + r * 7 * DAY + rng.randint(0, 120) * MIN for r in range(N_RACES)]
    race_ids = [f"R{r + 1:02d}" for r in range(N_RACES)]

    race_events: list[dict] = []
    swaps: list[dict] = []  # {"old","new","race","mode","t"}
    items: list[_Item] = []
    cuts: list[_Cut] = []
    truth: list[list[dict]] = []  # per race: entered birds with their first item
    swap_counter = 0
    visitor_counter = 0
    lost_total = 0

    for r in range(N_RACES):
        release = releases[r]
        base_km = rng.randint(110, 370)
        distances = {lofts[li]: base_km * 1000 + rng.randint(-30, 30) * 1000 for li in range(N_LOFTS)}

        entered = {b.idx: rng.random() < 0.88 for b in birds}
        for li in range(N_LOFTS):  # at least two entered birds per loft
            mine = [b for b in birds if b.loft == li]
            while sum(entered[b.idx] for b in mine) < 2:
                entered[next(b.idx for b in mine if not entered[b.idx])] = True
        entry_ring = {b.idx: b.ring for b in birds}
        arrival_ring = dict(entry_ring)

        # ring swap for this race
        swap_bird = None
        swap_mode = SWAP_PLAN.get(r)
        if swap_mode:
            cut_lofts = {li for li, plan in CUT_PLAN.items() for (cr, _, _) in plan if cr == r}
            swap_bird = rng.choice([b for b in birds if entered[b.idx] and b.loft not in cut_lofts])
            old = swap_bird.ring
            swap_counter += 1
            new = f"UA-26-{7000 + swap_counter:04d}"
            if swap_mode == "chain":
                swap_counter += 1
                final = f"UA-26-{7000 + swap_counter:04d}"
                swaps.append({"old": old, "new": new, "race": r, "mode": "early", "t": releases[r] - 4 * DAY})
                swaps.append({"old": new, "new": final, "race": r, "mode": "late", "t": releases[r] - 3 * DAY})
            else:
                final = new
                swaps.append({"old": old, "new": new, "race": r, "mode": swap_mode, "t": releases[r] - 3 * DAY})
            arrival_ring[swap_bird.idx] = final

        race_items: list[_Item] = []
        race_truth: list[dict] = []
        firsts: dict[int, _Item] = {}
        for b in birds:
            is_entered = entered[b.idx]
            lost = is_entered and b is not swap_bird and rng.random() < 0.08
            lost_total += lost
            speed10 = min(17000, max(9000, b.base10 + rng.randint(-1500, 1500)))
            if not lost:
                flight = (distances[lofts[b.loft]] * 600000 * 2 + speed10) // (2 * speed10)
                first = _Item(release + flight, timers[b.loft], r, arrival_ring[b.idx], "first", is_entered)
                race_items.append(first)
                firsts[b.idx] = first
                if rng.random() < 0.25:
                    t = first.t
                    for _ in range(rng.randint(1, 2)):
                        t += rng.randint(120, 5400) * SEC
                        race_items.append(_Item(t, timers[b.loft], r, arrival_ring[b.idx], "repeat", is_entered))
            if is_entered and rng.random() < 0.15:
                pre_t = release - rng.randint(600, 10800) * SEC
                race_items.append(_Item(pre_t, timers[b.loft], r, arrival_ring[b.idx], "pre", is_entered))
            if is_entered:
                race_truth.append({
                    "bird": b, "entry_ring": entry_ring[b.idx], "first": None if lost else firsts[b.idx],
                    "swap": swap_mode if b is swap_bird else None,
                })

        for _ in range(rng.randint(1, 3)):  # strangers that are in no race
            visitor_counter += 1
            ring = f"UA-26-{8000 + visitor_counter:04d}"
            timer = timers[rng.randrange(N_LOFTS)]
            t = release + rng.randint(3600, 18000) * SEC
            race_items.append(_Item(t, timer, r, ring, "visitor", False))
            if rng.random() < 0.5:
                race_items.append(_Item(t + rng.randint(300, 3600) * SEC, timer, r, ring, "visitor_repeat", False))

        # a timer cannot log two entries within 30 s: bump later ones (truth moves with them)
        for timer in timers:
            for group in (lambda i: i.kind == "pre", lambda i: i.kind != "pre"):
                mine = sorted((i for i in race_items if i.timer == timer and group(i)), key=lambda i: i.t)
                for prev, cur in zip(mine, mine[1:]):
                    cur.t = max(cur.t, prev.t + MIN_SPACING)
        assert all(i.t < release for i in race_items if i.kind == "pre")

        # power cuts that land in this race
        for li, plan in CUT_PLAN.items():
            for cr, where, mode in plan:
                if cr != r:
                    continue
                timer = timers[li]
                if where == "mid":
                    window = sorted((i for i in race_items if i.timer == timer and i.kind != "pre"), key=lambda i: i.t)
                    first_pos = [k for k, i in enumerate(window) if i.kind == "first" and i.entered]
                    if not first_pos:
                        continue
                    pos = first_pos[max(1, len(first_pos) // 2)] if len(first_pos) > 1 else first_pos[0]
                    prev_t = window[pos - 1].t if pos > 0 else release
                    power_t = (prev_t + (window[pos].t - prev_t) // 2) // SEC * SEC
                    check_t = None if mode == "never" else window[-1].t // SEC * SEC + rng.randint(3600, 10800) * SEC
                else:  # "after": between this race and the next
                    power_t = release + rng.randint(30 * 3600, 60 * 3600) * SEC
                    check_t = power_t + rng.randint(1800, 10800) * SEC
                cuts.append(_Cut(timer, r, power_t, check_t, mode))

        items.extend(race_items)
        race_events.append({
            "type": "race", "race_id": race_ids[r], "release_at": iso(release),
            "entries": [{"ring": entry_ring[b.idx], "loft_id": lofts[b.loft]} for b in birds if entered[b.idx]],
            "distances_m": distances,
        })
        truth.append(race_truth)
        for b in birds:
            b.ring = arrival_ring[b.idx]  # newest ring from now on

    # ---- timer event streams: true-time order == seq order ----
    raw: dict[str, list[dict]] = {t: [] for t in timers}
    for it in items:
        raw[it.timer].append({"t": it.t, "type": "arrival", "race": it.race, "ring": it.ring, "item": it})
    for c in cuts:
        raw[c.timer].append({"t": c.power_on_t, "type": "power_on", "cut": c})
        if c.check_t is not None:
            raw[c.timer].append({"t": c.check_t, "type": "clock_check", "cut": c})
    for li in PERIOD0_CHECK_LOFTS:
        raw[timers[li]].append({"t": releases[0] + 14 * HOUR + rng.randint(0, 3600) * SEC, "type": "clock_check", "cut": None})

    events: list[dict] = list(race_events)
    swap_idx: dict[int, dict] = {}  # event index -> swap ("never" swaps are never sent)
    for s in swaps:
        if s["mode"] != "never":
            swap_idx[len(events)] = s
            events.append({"type": "ring_replaced", "old_ring": s["old"], "new_ring": s["new"]})

    meta: dict[int, dict] = {}  # event index -> delivery meta
    for ti, timer in enumerate(timers):
        stream = sorted(raw[timer], key=lambda e: e["t"])
        assert len({e["t"] for e in stream}) == len(stream)
        my_cuts = sorted((c for c in cuts if c.timer == timer), key=lambda c: c.power_on_t)

        def clock_of(t: int) -> int:
            last = None
            for c in my_cuts:
                if c.power_on_t <= t:
                    last = c
            return t if last is None else CLOCK_RESET_MS + (t - last.power_on_t)

        for seq, e in enumerate(stream, start=1):
            ev = {"type": e["type"], "timer_id": timer, "seq": seq}
            if e["type"] == "arrival":
                ev.update(race_id=race_ids[e["race"]], ring=e["ring"])
            ev["clock"] = iso(clock_of(e["t"]))
            if e["type"] == "clock_check":
                ev["true_time"] = iso(e["t"])
            meta[len(events)] = {"t": e["t"], "type": e["type"], "timer": timer, "cut": e.get("cut"), "item": e.get("item")}
            events.append(ev)

    # ---- expected results from ground truth ----
    def period_resolved(timer: str, t: int) -> tuple[bool, str]:
        mine = sorted((c for c in cuts if c.timer == timer and c.power_on_t <= t), key=lambda c: c.power_on_t)
        if not mine:
            return True, "normal"
        return mine[-1].check_t is not None, mine[-1].mode

    expected: dict[str, list[dict]] = {}
    absent: dict[str, dict[str, str]] = {}
    timed_after = Counter()
    for r in range(N_RACES):
        rows = []
        absent[race_ids[r]] = {}
        for tr in truth[r]:
            first: _Item | None = tr["first"]
            ring = tr["entry_ring"]
            if first is None:
                absent[race_ids[r]][ring] = "lost"
                continue
            if tr["swap"] == "never":
                absent[race_ids[r]][ring] = "ring_swap_never"
                continue
            ok, mode = period_resolved(first.timer, first.t)
            if not ok:
                absent[race_ids[r]][ring] = "clock_unresolved"
                continue
            if mode in ("late", "very_late"):
                timed_after["timed_after_late_clock_check"] += 1
            if tr["swap"]:
                timed_after[f"timed_after_{tr['swap']}_ring_swap"] += 1
            distance = race_events[r]["distances_m"][lofts[tr["bird"].loft]]
            flight = first.t - releases[r]
            rows.append((Fraction(distance * 60000, flight), ring, speed_m_per_min(distance, flight)))
        rows.sort(key=lambda x: (-x[0], x[1]))
        expected[race_ids[r]] = [{"ring": ring, "speed_m_per_min": v} for _, ring, v in rows]

    delivery, delivery_chaos = _plan_delivery(seed, events, meta, swap_idx, releases, race_ids, timers)

    chaos = Counter(timed_after)
    chaos.update(delivery_chaos)
    chaos["pre_release_entry"] = sum(i.kind == "pre" for i in items)
    chaos["repeat_entry"] = sum(i.kind == "repeat" for i in items)
    chaos["visitor_entry"] = sum(i.kind == "visitor" for i in items)
    chaos["unentered_bird_arrival"] = sum(i.kind == "first" and not i.entered for i in items)
    chaos["lost_bird"] = lost_total
    chaos["power_cut"] = len(cuts)
    chaos["second_power_cut"] = sum(
        1 for tm in timers if sum(c.timer == tm for c in cuts) > 1
    )
    chaos["clock_check_late"] = sum(c.mode == "late" for c in cuts)
    chaos["clock_check_very_late"] = sum(c.mode == "very_late" for c in cuts)
    chaos["clock_check_never"] = sum(c.check_t is None for c in cuts)
    chaos["period0_clock_check"] = len(PERIOD0_CHECK_LOFTS)
    chaos["ring_swap_never"] = sum(s["mode"] == "never" for s in swaps)
    chaos["ring_swap_chain"] = sum(m == "chain" for m in SWAP_PLAN.values())
    chaos["timer_id_differs_from_loft_id"] = sum(t != l for t, l in zip(timers, lofts))
    for reason in ("lost", "ring_swap_never", "clock_unresolved"):
        chaos[f"absent_{reason}"] = sum(v == reason for d in absent.values() for v in d.values())

    return Season(seed, events, delivery, expected, dict(sorted(chaos.items())), absent)


def _plan_delivery(seed, events, meta, swap_idx, releases, race_ids, timers):
    """Decide when each event reaches the app: delays, offline bursts, duplicates."""
    drng = random.Random(f"pigeon-delivery-{seed}")
    n_races = len(releases)

    def window_race(t: int) -> int | None:
        found = None
        for r in range(n_races):
            if releases[r] <= t:
                found = r
        return found

    bursts: dict[tuple[str, int], int] = {}
    for timer in timers:
        for r in range(n_races):
            if drng.random() < 0.3:
                bursts[(timer, r)] = releases[r] + 16 * HOUR + drng.randint(1, 6) * HOUR

    used_bursts: set[tuple[str, int]] = set()
    first_at: dict[int, int] = {}
    for i, ev in enumerate(events):
        if ev["type"] == "race":
            r = race_ids.index(ev["race_id"])
            if r in LATE_RACE_EVENT:
                d = releases[r] + drng.randint(4, 9) * HOUR
            else:
                d = releases[r] - 2 * DAY + drng.randint(0, 7200) * SEC
        elif ev["type"] == "ring_replaced":
            s = swap_idx[i]
            if s["mode"] == "late":
                d = releases[s["race"]] + drng.randint(1, 5) * DAY + drng.randint(0, DAY // SEC) * SEC
            else:
                d = s["t"] + drng.randint(0, 3600) * SEC
        else:
            m = meta[i]
            t = m["t"]
            r = window_race(t)
            flush = bursts.get((m["timer"], r)) if r is not None else None
            if m["type"] == "clock_check" and m["cut"] is not None and m["cut"].mode == "late":
                d = t + drng.randint(4, 20) * HOUR
            elif m["type"] == "clock_check" and m["cut"] is not None and m["cut"].mode == "very_late":
                d = t + drng.randint(40, 70) * HOUR
            elif flush is not None and t < releases[r] + 16 * HOUR and t >= releases[r]:
                d = flush + drng.randint(0, 300_000)  # a burst, internally shuffled by jitter
                used_bursts.add((m["timer"], r))
            else:
                d = t + drng.randint(0, 90_000)
        first_at[i] = d

    sends: list[tuple[int, int, int]] = []  # (deliver_at, order, event index)
    order = 0
    duplicates = 0
    for i in range(len(events)):
        times = [first_at[i]]
        if drng.random() < 0.12:
            times += [first_at[i] + drng.randint(1, 900) * SEC for _ in range(drng.randint(1, 2))]
        if drng.random() < 0.02:
            times.append(first_at[i] + drng.randint(1, 3) * DAY)
        duplicates += len(times) - 1
        for d in times:
            sends.append((d, order, i))
            order += 1
    sends.sort()
    delivery = [dict(events[i]) for _, _, i in sends]

    chaos: Counter = Counter()
    chaos["duplicate_delivery"] = duplicates
    chaos["burst"] = len(used_bursts)
    race_first = {ev["race_id"]: first_at[i] for i, ev in enumerate(events) if ev["type"] == "race"}
    chaos["arrival_before_race"] = sum(
        1 for i, ev in enumerate(events) if ev["type"] == "arrival" and first_at[i] < race_first[ev["race_id"]]
    )
    for i, s in swap_idx.items():
        before = first_at[i] < race_first[race_ids[s["race"]]]
        chaos["ring_swap_before_race" if before else "ring_swap_late"] += 1
    return delivery, chaos
