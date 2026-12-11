"""FastAPI app (spec §5). Handlers stay thin: load facts, call the domain, serialise."""

from __future__ import annotations

import dataclasses
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from pigeon.domain.audit import timer_audit
from pigeon.domain.models import Anomaly
from pigeon.domain.results import compute_results, race_report
from pigeon.domain.season import season_stats

from .schemas import Event
from .store import Store


def to_json(value: Any) -> Any:
    """Dataclasses -> plain JSON values. Decimals become JSON numbers only here, at the edge."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_json(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, (list, tuple)):
        return [to_json(v) for v in value]
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return value


def create_app(database_url: str | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = Store(database_url or os.environ["DATABASE_URL"])
        store.open()
        app.state.store = store
        yield
        store.close()

    app = FastAPI(title="Pigeon club race engine", lifespan=lifespan)

    def store_of(request: Request) -> Store:
        return request.app.state.store

    def require_race(store: Store, race_id: str):
        race = store.load_race(race_id)
        if race is None:
            raise HTTPException(404, f"unknown race {race_id!r}")
        return race

    @app.post("/events")
    def post_event(event: Event, request: Request):
        outcome = store_of(request).ingest(event)
        if outcome == "conflict":
            return JSONResponse(
                {"status": "conflict",
                 "detail": "same key already stored with a different payload; first one kept"},
                status_code=409)
        return {"status": outcome}

    @app.get("/races")
    def list_races(request: Request):
        races = sorted(store_of(request).load_races(), key=lambda r: (r.release_at, r.race_id))
        return [{"race_id": r.race_id, "release_at": to_json(r.release_at),
                 "entries": len(r.entries)} for r in races]

    @app.get("/races/{race_id}/results")
    def results(race_id: str, request: Request):
        store = store_of(request)
        race = require_race(store, race_id)
        rows = compute_results(race, store.load_timer_events(), store.load_ring_swaps())
        return [{"ring": r.ring, "speed_m_per_min": float(r.speed_m_per_min)} for r in rows]

    @app.get("/races/{race_id}/report")
    def report(race_id: str, request: Request):
        store = store_of(request)
        race = require_race(store, race_id)
        return to_json(race_report(race, store.load_timer_events(), store.load_ring_swaps()))

    @app.get("/timers/audit")
    def audit(request: Request):
        store = store_of(request)
        audits = timer_audit(store.load_timer_events(), store.load_races(),
                             store.load_ring_swaps())
        conflicts: dict[str, list[Anomaly]] = {}
        for timer_id, seq, n in store.seq_conflicts():
            conflicts.setdefault(timer_id, []).append(Anomaly(
                "seq_conflict", seq,
                f"{n} resend(s) of seq {seq} with a different payload; first one kept"))
        merged = [dataclasses.replace(a, anomalies=a.anomalies + tuple(conflicts.get(a.timer_id, ())))
                  for a in audits]
        return to_json(merged)

    @app.get("/season/birds")
    def season(request: Request):
        store = store_of(request)
        return to_json(season_stats(store.load_races(), store.load_timer_events(),
                                    store.load_ring_swaps()))

    @app.get("/health")
    def health(request: Request):
        try:
            store_of(request).ping()
        except Exception as exc:
            raise HTTPException(503, f"database unreachable: {type(exc).__name__}")
        return {"status": "ok"}

    return app


app = create_app()
