from datetime import datetime, timezone

import pytest

from src.pipeline.bootstrap import run_full_refresh
from tests_support import store_image

NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
COMPLETE = {"incident_id": "S1-REAL-1", "status": "confirmed", "coordinates_lat": 43.5, "coordinates_lon": 51.0,
            "image_id": "A", "detected_at": NOW, "confirmed_by": "reviewer-1", "confirmed_at": NOW,
            "pollution_type": "oil_hydrocarbon", "toxicity_score": 0.8, "detection_confidence": 0.7}
FRAME = {"incident_id": "S1-REAL-1", "horizon_week": 1, "forecast_day": 2.0,
         "centroid_lat": 43.6, "centroid_lon": 51.2}

@pytest.fixture(autouse=True)
def image(db):
    store_image(db, "A", NOW)

def scores(db, incidents, frames):
    for i in incidents:
        db.upsert_incident(i)
    for f in frames:
        db.insert_forecast(f)
    result = run_full_refresh(db)
    return result["risk"], db.risk_scores()

def test_no_score_without_a_forecast(db):
    risk, rows = scores(db, [COMPLETE], [])
    assert rows == [] and risk["incidents_scored"] == 0

@pytest.mark.parametrize("field", ["coordinates_lat", "coordinates_lon", "toxicity_score", "detection_confidence"])
def test_no_score_when_an_input_is_missing(db, field):
    _, rows = scores(db, [{**COMPLETE, field: None}], [FRAME])
    assert rows == []

def test_only_assets_the_forecast_reaches_are_scored(db):
    risk, rows = scores(db, [COMPLETE], [FRAME])
    ids = {r["asset_id"] for r in rows}
    assert risk["incidents_scored"] == 1
    assert "PORT_AKTAU" in ids and "PORT_BAKU" not in ids
    assert {r["arrival_days"] for r in rows} == {2.0}

def test_one_broken_incident_does_not_stop_the_others(db):
    broken = {**COMPLETE, "incident_id": "S1-BROKEN"}
    bad_frame = {**FRAME, "incident_id": "S1-BROKEN", "centroid_lat": None}
    risk, rows = scores(db, [broken, COMPLETE], [bad_frame, FRAME])
    assert {r["incident_id"] for r in rows} == {"S1-REAL-1"} and risk["incidents_scored"] == 1

def test_old_scores_go_when_the_forecast_changes(db):
    db.upsert_incident(COMPLETE)
    db.insert_forecast(FRAME)
    run_full_refresh(db)
    assert db.risk_scores()
    with db.transaction() as conn:
        conn.execute("UPDATE forecasts SET centroid_lat = 38.0")
    run_full_refresh(db)
    assert db.risk_scores() == []
