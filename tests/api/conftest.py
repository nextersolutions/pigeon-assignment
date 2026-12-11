"""Real-Postgres fixtures. DB-backed tests skip when TEST_DATABASE_URL is unset."""

import os

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from pigeon.api.main import create_app
from pigeon.api.store import DDL


@pytest.fixture(scope="session")
def db_url():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    name = conninfo_to_dict(url)["dbname"]
    with psycopg.connect(make_conninfo(url, dbname="postgres"), autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    with psycopg.connect(url) as conn:
        conn.execute(DDL)
    return url


@pytest.fixture
def make_client(db_url):
    """Factory for fresh app instances on one database; truncates first (lifespan runs on enter)."""
    with psycopg.connect(db_url) as conn:
        conn.execute("TRUNCATE timer_events, races, ring_swaps, rejected_events RESTART IDENTITY")
    opened = []

    def make():
        c = TestClient(create_app(db_url))
        c.__enter__()
        opened.append(c)
        return c

    yield make
    for c in opened:
        c.__exit__(None, None, None)


@pytest.fixture
def client(make_client):
    return make_client()
