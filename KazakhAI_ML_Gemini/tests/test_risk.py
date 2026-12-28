from src.pipeline.bootstrap import run_full_refresh
from src.storage.db import CaspianDatabase

COMPLETE = {"incident_id": "S1-REAL-1", "status": "active", "coordinates_lat": 43.5, "coordinates_lon": 51.0,
            "pollution_type": "oil_hydrocarbon", "toxicity_score": 0.8, "detection_confidence": 0.7}
FRAME = {"incident_id": "S1-REAL-1", "horizon_week": 1, "forecast_day": 2.0,
         "centroid_lat": 43.6, "centroid_lon": 51.2}

def scores(tmp_path, incidents, frames):
    db = CaspianDatabase(tmp_path / "r.db")
    for i in incidents:
        db.upsert_incident(i)
    for f in frames:
        db.insert_forecast(f)
    db.commit()
    result = run_full_refresh(db)
    return result["risk"], db.risk_scores()

def test_no_score_without_a_forecast(tmp_path):
    risk, rows = scores(tmp_path, [COMPLETE], [])
    assert rows == [] and risk["incidents_scored"] == 0

def test_no_score_when_an_input_is_missing(tmp_path):
    for field in ("coordinates_lat", "coordinates_lon", "toxicity_score", "detection_confidence"):
        (tmp_path / field).mkdir()
        _, rows = scores(tmp_path / field, [{**COMPLETE, field: None}], [FRAME])
        assert rows == [], field

def test_only_assets_the_forecast_reaches_are_scored(tmp_path):
    risk, rows = scores(tmp_path, [COMPLETE], [FRAME])
    ids = {r["asset_id"] for r in rows}
    assert risk["incidents_scored"] == 1
    assert "PORT_AKTAU" in ids and "PORT_BAKU" not in ids
    assert {r["arrival_days"] for r in rows} == {2.0}

def test_one_broken_incident_does_not_stop_the_others(tmp_path):
    broken = {**COMPLETE, "incident_id": "S1-BROKEN"}
    bad_frame = {**FRAME, "incident_id": "S1-BROKEN", "centroid_lat": None}
    risk, rows = scores(tmp_path, [broken, COMPLETE], [bad_frame, FRAME])
    assert {r["incident_id"] for r in rows} == {"S1-REAL-1"} and risk["incidents_scored"] == 1

def test_old_scores_go_when_the_forecast_changes(tmp_path):
    db = CaspianDatabase(tmp_path / "s.db")
    db.upsert_incident(COMPLETE)
    db.insert_forecast(FRAME)
    run_full_refresh(db)
    assert db.risk_scores()
    db.conn.execute("UPDATE forecasts SET centroid_lat = 38.0")
    run_full_refresh(db)
    assert db.risk_scores() == []
