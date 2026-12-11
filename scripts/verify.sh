#!/usr/bin/env bash
# End-to-end check a reviewer can run on a clean machine with only Docker.
# 1) tests against real Postgres  2) simulator sends a season and verifies results
# 3) re-sending is a no-op        4) data survives `down` + `up`
set -euo pipefail
cd "$(dirname "$0")/.."

step() { printf '\n=== %s\n' "$*"; }

step "build"
docker compose build

step "start db + app"
docker compose up -d --wait db app

step "unit + integration tests (real Postgres)"
docker compose run --rm tests

step "simulator: send seeded season, verify results"
docker compose run --rm simulator

step "simulator again: every event is a duplicate, results unchanged"
docker compose run --rm simulator

step "persistence: down (keeping the volume), up, verify without re-sending"
docker compose down
docker compose up -d --wait db app
docker compose run --rm simulator python -m pigeon.simulator verify --base-url http://app:8000

step "sample output"
curl -s http://localhost:8000/races | head -c 400; echo
echo
echo "ALL CHECKS PASSED. Explore: http://localhost:8000/docs   Stop: docker compose down (-v to wipe data)"
