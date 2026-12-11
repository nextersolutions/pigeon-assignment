"""Postgres persistence (spec §5.2, §5.3). Plain SQL, no ORM.

Writes are `INSERT ... ON CONFLICT DO NOTHING RETURNING`; when nothing is inserted the
stored payload is compared with the incoming one, so concurrent retries are safe.
"""

from __future__ import annotations

from typing import Any, Literal

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from pigeon.domain.models import Race, RingReplaced, TimerEvent

from .schemas import (
    Event,
    race_from_payload,
    timer_event_from_payload,
)

Outcome = Literal["accepted", "duplicate", "conflict"]

DDL = """
SELECT pg_advisory_xact_lock(724001);
CREATE TABLE IF NOT EXISTS timer_events (
    timer_id text NOT NULL, seq bigint NOT NULL, type text NOT NULL, payload jsonb NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (timer_id, seq));
CREATE TABLE IF NOT EXISTS races (
    race_id text PRIMARY KEY, payload jsonb NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS ring_swaps (
    old_ring text NOT NULL, new_ring text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (old_ring, new_ring));
CREATE TABLE IF NOT EXISTS rejected_events (
    id bigserial PRIMARY KEY, kind text NOT NULL, key text NOT NULL, payload jsonb NOT NULL,
    reason text NOT NULL, received_at timestamptz NOT NULL DEFAULT now());
"""


class Store:
    def __init__(self, database_url: str, max_size: int = 10):
        self.pool = ConnectionPool(database_url, min_size=1, max_size=max_size, open=False)

    def open(self) -> None:
        self.pool.open(wait=True, timeout=30)
        with self.pool.connection() as conn:
            conn.execute(DDL)

    def close(self) -> None:
        self.pool.close()

    def ping(self) -> None:
        with self.pool.connection() as conn:
            conn.execute("SELECT 1")

    # ------------------------------------------------------------ writes

    def ingest(self, event: Event) -> Outcome:
        p = event.payload()
        kind = p["type"]
        with self.pool.connection() as conn:
            if kind == "ring_replaced":
                row = conn.execute(
                    "INSERT INTO ring_swaps (old_ring, new_ring) VALUES (%s, %s) "
                    "ON CONFLICT DO NOTHING RETURNING 1", (p["old_ring"], p["new_ring"])
                ).fetchone()
                return "accepted" if row else "duplicate"

            if kind == "race":
                key = p["race_id"]
                row = conn.execute(
                    "INSERT INTO races (race_id, payload) VALUES (%s, %s) "
                    "ON CONFLICT DO NOTHING RETURNING 1", (key, Jsonb(p))
                ).fetchone()
                stored_sql, stored_args, log_kind = (
                    "SELECT payload FROM races WHERE race_id = %s", (key,), "race")
            else:
                key = f"{p['timer_id']}#{p['seq']}"
                row = conn.execute(
                    "INSERT INTO timer_events (timer_id, seq, type, payload) VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT DO NOTHING RETURNING 1",
                    (p["timer_id"], p["seq"], kind, Jsonb(p)),
                ).fetchone()
                stored_sql, stored_args, log_kind = (
                    "SELECT payload FROM timer_events WHERE timer_id = %s AND seq = %s",
                    (p["timer_id"], p["seq"]), "timer_event")
            if row:
                return "accepted"
            stored = conn.execute(stored_sql, stored_args).fetchone()[0]
            if stored == p:
                return "duplicate"
            conn.execute(
                "INSERT INTO rejected_events (kind, key, payload, reason) VALUES (%s, %s, %s, %s)",
                (log_kind, key, Jsonb(p), "same key, different payload; first one kept"),
            )
            return "conflict"

    # ------------------------------------------------------------- reads

    def _payloads(self, sql: str) -> list[dict[str, Any]]:
        with self.pool.connection() as conn:
            return [r[0] for r in conn.execute(sql).fetchall()]

    def load_races(self) -> list[Race]:
        return [race_from_payload(p) for p in self._payloads("SELECT payload FROM races")]

    def load_race(self, race_id: str) -> Race | None:
        with self.pool.connection() as conn:
            row = conn.execute("SELECT payload FROM races WHERE race_id = %s", (race_id,)).fetchone()
        return race_from_payload(row[0]) if row else None

    def load_timer_events(self) -> list[TimerEvent]:
        return [timer_event_from_payload(p)
                for p in self._payloads("SELECT payload FROM timer_events")]

    def load_ring_swaps(self) -> list[RingReplaced]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT old_ring, new_ring FROM ring_swaps").fetchall()
        return [RingReplaced(o, n) for o, n in rows]

    def seq_conflicts(self) -> list[tuple[str, int, int]]:
        """(timer_id, seq, number of conflicting resends) from the rejected-events log."""
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT payload->>'timer_id', (payload->>'seq')::bigint, count(*) "
                "FROM rejected_events WHERE kind = 'timer_event' "
                "GROUP BY 1, 2 ORDER BY 1, 2"
            ).fetchall()
        return [(t, s, n) for t, s, n in rows]
