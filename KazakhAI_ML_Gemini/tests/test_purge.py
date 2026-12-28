from src.pipeline.bootstrap import run_full_refresh
from src.storage.db import CaspianDatabase

PURGED = ["incidents", "forecasts", "risk_scores", "energy_impacts", "heatmap_cells",
          "anomaly_masks", "sea_level", "trends", "weather_history"]

def rows(db, table):
    return db.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

def old_demo_db(path):
    db = CaspianDatabase(path)
    db.conn.execute("INSERT INTO schema_version (version) VALUES (1)")
    db.upsert_incident({"incident_id": "SPILL_2026_001_BAKU_HARBOR", "status": "active"})
    db.insert_forecast({"incident_id": "SPILL_2026_001_BAKU_HARBOR", "horizon_week": 1})
    db.upsert_sea_level({"period": "2016", "level_cm": 0.0})
    db.insert_weather({"observed_at": "2026-08-05", "wind_speed_ms": 20.0})
    db.commit()
    return db

def test_fresh_start_is_empty(tmp_path):
    db = CaspianDatabase(tmp_path / "a.db")
    assert set(run_full_refresh(db)) == {"status", "stats", "risk"}
    assert all(rows(db, t) == 0 for t in PURGED)
    assert rows(db, "infrastructure") == 23

def test_saved_demo_rows_are_deleted(tmp_path):
    db = old_demo_db(tmp_path / "b.db")
    assert db.purge_demo_data() is True
    assert all(rows(db, t) == 0 for t in PURGED)

def test_real_incident_survives_later_restarts(tmp_path):
    db = old_demo_db(tmp_path / "c.db")
    run_full_refresh(db)
    db.upsert_incident({"incident_id": "S1-REAL-1", "status": "active",
                        "coordinates_lat": 42.0, "coordinates_lon": 51.0})
    db.commit()
    db.close()
    again = CaspianDatabase(tmp_path / "c.db")
    run_full_refresh(again)
    assert again.purge_demo_data() is False
    assert [i["incident_id"] for i in again.all_incidents()] == ["S1-REAL-1"]
