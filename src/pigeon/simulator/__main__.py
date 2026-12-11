"""``python -m pigeon.simulator {run,send,verify,dump}``."""

from __future__ import annotations

import argparse
import json
import os
import sys
from decimal import Decimal

from .scenario import DEFAULT_SEED, build_season
from .sender import SendError, send_events, wait_for_health
from .verify import verify


def _default(o):
    if isinstance(o, Decimal):
        return float(o)  # JSON output only
    raise TypeError(type(o))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m pigeon.simulator")
    p.add_argument("command", choices=["run", "send", "verify", "dump"])
    p.add_argument("--base-url", default=os.environ.get("PIGEON_BASE_URL", "http://localhost:8000"))
    p.add_argument("--seed", type=int, default=int(os.environ.get("SIMULATOR_SEED", DEFAULT_SEED)))
    p.add_argument("--out", default="season.json", help="dump: output file")
    p.add_argument("--wait", type=float, default=60.0, help="run: seconds to wait for /health")
    args = p.parse_args(argv)

    season = build_season(args.seed)
    if args.command == "dump":
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"seed": season.seed, "events": season.events, "delivery": season.delivery,
                       "expected": season.expected, "chaos": season.chaos}, f, default=_default, indent=1)
        print(f"wrote {args.out}: {len(season.events)} events, {len(season.delivery)} deliveries")
        return 0
    try:
        if args.command == "run":
            wait_for_health(args.base_url, args.wait)
        if args.command in ("run", "send"):
            s = send_events(args.base_url, season.delivery)
            print(f"sent {s.sent} events: {s.accepted - s.duplicates} new, {s.duplicates} duplicates ignored, {s.retries} retries")
        if args.command in ("run", "verify"):
            report = verify(args.base_url, season.expected)
            print(report.summary())
            return 0 if report.ok else 1
    except SendError as exc:
        print(f"send failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
