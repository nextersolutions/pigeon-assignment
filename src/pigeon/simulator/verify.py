"""Fetch /races/{id}/results for every race and diff against the oracle's expectations."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal

import httpx


@dataclass
class VerifyReport:
    races: int = 0
    expected_rows: int = 0
    mismatches: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.mismatches

    def summary(self) -> str:
        head = f"{self.races} races, {self.expected_rows} expected results: "
        if self.ok:
            return head + "OK"
        return head + f"{len(self.mismatches)} MISMATCH(ES)\n" + "\n".join(self.mismatches)


def verify(base_url: str, expected: dict[str, list[dict]], *, client: httpx.Client | None = None) -> VerifyReport:
    """Exact match on order, ring and speed (speeds compared as Decimal)."""
    own = client is None
    client = client or httpx.Client(base_url=base_url, timeout=30.0)
    report = VerifyReport()
    try:
        for race_id, rows in expected.items():
            report.races += 1
            report.expected_rows += len(rows)
            resp = client.get(f"/races/{race_id}/results")
            if resp.status_code != 200:
                report.mismatches.append(f"{race_id}: HTTP {resp.status_code}")
                continue
            got = [(row["ring"], Decimal(str(row["speed_m_per_min"])))
                   for row in json.loads(resp.text, parse_float=Decimal)]
            want = [(row["ring"], row["speed_m_per_min"]) for row in rows]
            if got != want:
                report.mismatches.append(f"{race_id}: " + _diff(want, got))
    finally:
        if own:
            client.close()
    return report


def _diff(want: list[tuple], got: list[tuple]) -> str:
    missing = [w for w in want if w[0] not in {g[0] for g in got}]
    extra = [g for g in got if g[0] not in {w[0] for w in want}]
    wrong = [(w, g) for w in want for g in got if w[0] == g[0] and w[1] != g[1]]
    parts = [f"expected {len(want)} rows, got {len(got)}"]
    if missing:
        parts.append(f"missing {[m[0] for m in missing]}")
    if extra:
        parts.append(f"unexpected {[e[0] for e in extra]}")
    if wrong:
        parts.append("wrong speed " + ", ".join(f"{w[0]} want {w[1]} got {g[1]}" for w, g in wrong))
    if not (missing or extra or wrong):
        parts.append("same rows, different order")
    return "; ".join(parts)
