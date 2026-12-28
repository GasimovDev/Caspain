import os
import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

ADMIN_KEY = "test-admin-key"
STATION = {"wind_speed_ms": 5.0, "wind_direction_deg": 90.0,
           "rainfall_mm": 0.0, "air_temp_c": 10.0}

@pytest.fixture
def database_url():
    """An empty schema of its own for each test, removed afterwards."""
    server = os.environ.get("TEST_DATABASE_URL")
    if not server:
        pytest.fail("Set TEST_DATABASE_URL to an empty PostgreSQL database.")
    schema = f"test_{uuid.uuid4().hex}"
    with psycopg.connect(server, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        yield make_conninfo(server, options=f"-csearch_path={schema}")
        conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

@pytest.fixture
def db(database_url):
    from src.storage.db import Database
    database = Database(database_url)
    database.migrate()
    yield database
    database.close()

@pytest.fixture
def client(db, database_url, monkeypatch):
    """The API on a database that the worker has already refreshed once."""
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("ADMIN_API_KEY", ADMIN_KEY)
    import api.app as app_module
    from src.pipeline.bootstrap import run_full_refresh
    run_full_refresh(db)
    from src.ingestion import weather_ingest
    monkeypatch.setattr(app_module, "_db", None)
    monkeypatch.setattr(weather_ingest, "_fetch_station",
                        lambda lat, lon, timeout=15: dict(STATION))
    with TestClient(app_module.app) as c:
        yield c
