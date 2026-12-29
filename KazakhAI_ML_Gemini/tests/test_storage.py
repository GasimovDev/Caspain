import logging
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from src.storage.db import Database, DatabaseError, open_database

READING = {"observed_at": "2026-12-28T10:00:00+00:00", "coordinates_lat": 43.65, "coordinates_lon": 51.26,
           "wind_speed_ms": 6.5, "wind_direction_deg": 120.0, "source": "test"}

def test_migrate_twice_changes_nothing(database_url):
    db = Database(database_url)
    assert db.migrate() == ["001_start.sql", "002_checks.sql", "003_reviews.sql", "004_satellites.sql", "005_types.sql", "006_forecast.sql"]
    db.insert_weather(READING)
    assert db.migrate() == []
    assert db.stats()["weather_records"] == 1
    db.close()

def test_two_services_can_start_at_the_same_moment(database_url):
    databases = [Database(database_url) for _ in range(4)]
    applied, start = [], threading.Barrier(4)
    def run(db):
        start.wait()
        applied.append(db.migrate())
    threads = [threading.Thread(target=run, args=(db,)) for db in databases]
    for t in threads: t.start()
    for t in threads: t.join()
    for db in databases: db.close()
    assert sorted(applied) == [[], [], [], ["001_start.sql", "002_checks.sql", "003_reviews.sql", "004_satellites.sql", "005_types.sql", "006_forecast.sql"]]

def test_reading_does_not_wait_for_a_writer(db):
    answer = {}
    def read():
        began = time.monotonic()
        answer["count"] = db.stats()["weather_records"]
        answer["seconds"] = time.monotonic() - began
    with db.transaction():
        db.insert_weather(READING)
        reader = threading.Thread(target=read)
        reader.start()
        reader.join(timeout=5)
        assert db.stats()["weather_records"] == 1  # the writer sees its own row
    assert answer["count"] == 0 and answer["seconds"] < 1
    assert db.stats()["weather_records"] == 1

def test_failed_transaction_leaves_nothing(db):
    with pytest.raises(ZeroDivisionError):
        with db.transaction():
            db.insert_weather(READING)
            1 / 0
    assert db.stats()["weather_records"] == 0

def test_times_come_back_in_utc(db):
    db.insert_weather({**READING, "observed_at": "2026-12-28T14:00:00+04:00"})
    stored = db.weather(limit=10)[0]["observed_at"]
    assert stored == datetime(2026, 12, 28, 10, tzinfo=timezone.utc)
    assert stored.isoformat() == "2026-12-28T10:00:00+00:00"

def test_missing_setting_stops_the_server(monkeypatch):
    import api.app as app_module
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(app_module, "_db", None)
    with pytest.raises(DatabaseError, match="^DATABASE_URL is not set.$"):
        with TestClient(app_module.app):
            pass

# Nobody listens on port 1. 192.0.2.1 is reserved for documentation, so it never answers.
@pytest.mark.parametrize("host", ["127.0.0.1:1", "192.0.2.1:5432"])
def test_unreachable_database_stops_the_server(monkeypatch, caplog, host):
    import api.app as app_module
    monkeypatch.setenv("DATABASE_URL", f"postgresql://caspian:s3cret-word@{host}/x")
    monkeypatch.setattr(app_module, "_db", None)
    caplog.set_level(logging.DEBUG)
    began = time.monotonic()
    with pytest.raises(DatabaseError) as failure:
        with TestClient(app_module.app):
            pass
    assert time.monotonic() - began < 15
    assert "cannot be reached" in str(failure.value) and host.split(":")[0] in str(failure.value)
    assert "\n" not in str(failure.value)
    assert "s3cret" not in str(failure.value) + caplog.text

@pytest.mark.parametrize("password", ["s3cret@word", "s3cret/word", "s3cret%word"])
def test_badly_written_address_does_not_show_the_password(monkeypatch, caplog, password):
    monkeypatch.setenv("DATABASE_URL", f"postgresql://caspian:{password}@localhost/x")
    caplog.set_level(logging.DEBUG)
    with pytest.raises(DatabaseError) as failure:
        open_database()
    assert "special characters in the password" in str(failure.value)
    assert failure.value.__suppress_context__
    assert "s3cret" not in str(failure.value) + caplog.text
    assert "word" not in str(failure.value).replace("password", "") + caplog.text

def test_units_are_counted_from_the_first_of_the_month(db):
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    assert db.units_this_month(now) == 0
    this_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    for name, started, units in (("A", this_month, 40.5), ("B", now, 60), ("C", this_month - timedelta(seconds=1), 700),
                                 ("D", None, 0)):
        with db.transaction() as conn:
            conn.execute("INSERT INTO images (image_id, platform, captured_at, capture_ended_at, footprint, "
                         "sea_area_km2, started_at, units_spent) VALUES (%s, 'x', now(), now(), '{}', 1, %s, %s)",
                         (name, started, units))
    assert db.units_this_month(now) == 100.5
