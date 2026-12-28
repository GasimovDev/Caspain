import sqlite3
import pytest
from fastapi.testclient import TestClient
from src.pipeline.bootstrap import run_full_refresh
from src.storage.db import CaspianDatabase

PURGED = ["incidents", "forecasts", "risk_scores", "energy_impacts", "heatmap_cells",
          "anomaly_masks", "sea_level", "trends", "weather_history"]
DEMO = "SPILL_2026_001_BAKU_HARBOR"

def rows(db, table):
    return db.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

def run_old_release(path):
    """Leaves the file as the demo release does: its own columns, version 1 and demo rows."""
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT DEFAULT (datetime('now')));
        CREATE TABLE IF NOT EXISTS weather_history (
            record_id INTEGER PRIMARY KEY AUTOINCREMENT, observed_at TEXT, coordinates_lat REAL,
            coordinates_lon REAL, wind_speed_ms REAL, wind_direction_deg REAL, rainfall_mm REAL,
            sea_surface_temp_c REAL, source TEXT);
        CREATE TABLE IF NOT EXISTS incidents (
            incident_id TEXT PRIMARY KEY, location_name TEXT, coordinates_lat REAL, coordinates_lon REAL,
            pollution_type TEXT, size_km2 REAL, toxicity_score REAL, severity_index REAL,
            detection_confidence REAL, priority_score REAL, urgency_classification TEXT,
            coastline_distance_m REAL, population_density_sqkm REAL, in_protected_ecosystem_zone INTEGER,
            economic_impact_estimate_usd REAL, forecast_spread_rate_km2_day REAL, status TEXT, detected_at TEXT);
        CREATE TABLE IF NOT EXISTS forecasts (
            forecast_id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL, horizon_week INTEGER,
            forecast_day REAL, centroid_lat REAL, centroid_lon REAL, dispersion_radius_km REAL,
            spread_area_km2 REAL, remaining_mass_tons REAL, active_fraction REAL, beached_fraction REAL,
            confidence REAL, FOREIGN KEY (incident_id) REFERENCES incidents(incident_id));
        CREATE TABLE IF NOT EXISTS sea_level (
            record_id INTEGER PRIMARY KEY AUTOINCREMENT, period TEXT UNIQUE, level_cm REAL, change_cm REAL, trend TEXT);
        INSERT OR IGNORE INTO schema_version (version) VALUES (1);
        INSERT OR REPLACE INTO sea_level (period, level_cm) VALUES ('2016', 0.0);
        INSERT INTO weather_history (observed_at, wind_speed_ms, sea_surface_temp_c, source)
            VALUES ('2026-08-05', 20.0, 27.1, 'open-meteo-live'), ('2026-08-05', 9.0, 21.0, 'synthetic-fallback');
    """)
    con.execute("INSERT OR IGNORE INTO incidents (incident_id, status) VALUES (?, 'active')", (DEMO,))
    con.execute("INSERT INTO forecasts (incident_id, horizon_week) VALUES (?, 1)", (DEMO,))
    con.commit()
    con.close()

def add_real_rows(db):
    db.upsert_incident({"incident_id": "S1-REAL-1", "status": "active",
                        "coordinates_lat": 42.0, "coordinates_lon": 51.0})
    db.insert_forecast({"incident_id": "S1-REAL-1", "horizon_week": 1, "forecast_day": 1.0})
    db.insert_weather({"observed_at": "2026-12-28", "wind_speed_ms": 5.0, "air_temp_c": 3.0,
                       "source": "open-meteo-live"})
    db.commit()

def assert_only_real_rows(db):
    assert [i["incident_id"] for i in db.all_incidents()] == ["S1-REAL-1"]
    assert [rows(db, t) for t in ("forecasts", "weather_history", "sea_level")] == [1, 1, 0]

def test_fresh_start_is_empty(tmp_path):
    db = CaspianDatabase(tmp_path / "a.db")
    assert set(run_full_refresh(db)) == {"status", "stats", "risk"}
    assert all(rows(db, t) == 0 for t in PURGED)
    assert rows(db, "infrastructure") == 21

def test_saved_demo_rows_are_deleted_on_open(tmp_path):
    run_old_release(tmp_path / "b.db")
    db = CaspianDatabase(tmp_path / "b.db")
    assert all(rows(db, t) == 0 for t in PURGED)

def test_real_rows_survive_later_restarts(tmp_path):
    run_old_release(tmp_path / "c.db")
    db = CaspianDatabase(tmp_path / "c.db")
    add_real_rows(db)
    db.close()
    for _ in range(2):
        db = CaspianDatabase(tmp_path / "c.db")
        run_full_refresh(db)
        assert_only_real_rows(db)
        db.close()

def test_demo_rows_do_not_return_after_a_rollback(tmp_path):
    db = CaspianDatabase(tmp_path / "d.db")
    add_real_rows(db)
    db.close()
    run_old_release(tmp_path / "d.db")
    assert_only_real_rows(CaspianDatabase(tmp_path / "d.db"))

def test_server_does_not_start_when_demo_rows_cannot_be_deleted(tmp_path, monkeypatch):
    path = tmp_path / "e.db"
    CaspianDatabase(path).close()
    run_old_release(path)
    con = sqlite3.connect(path)
    con.execute("CREATE TRIGGER stop BEFORE DELETE ON incidents BEGIN SELECT RAISE(ABORT, 'disk trouble'); END")
    con.commit()
    con.close()
    monkeypatch.setenv("DATABASE_PATH", str(path))
    import api.app as app_module
    monkeypatch.setattr(app_module, "_db", None)
    with pytest.raises(sqlite3.Error):
        with TestClient(app_module.app):
            pass

def test_assets_that_left_the_list_leave_the_database(tmp_path):
    db = CaspianDatabase(tmp_path / "f.db")
    db.conn.execute("INSERT INTO infrastructure (asset_id, name) VALUES ('PIPE_OLD', 'Old pipeline')")
    db.upsert_incident({"incident_id": "S1-REAL-1", "status": "active"})
    db.upsert_risk_score({"incident_id": "S1-REAL-1", "asset_id": "PIPE_OLD", "risk_score": 1.0})
    db.commit()
    run_full_refresh(db)
    assert "PIPE_OLD" not in [a["asset_id"] for a in db.all_assets()]
    assert db.risk_scores() == []
