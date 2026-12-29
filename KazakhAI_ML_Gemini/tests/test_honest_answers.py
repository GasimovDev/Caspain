from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

PAUSED = {"energy-impact": {"incidents": {}},
          "trends": {"sea_level": [], "exposed_area": [],
                     "pollution_statistics": [], "projections": []},
          "trends/sea-level": {"records": []},
          "anomalies": {"masks": [], "count": 0},
          "heatmap/grid": {"grid_cells": []}}

@pytest.mark.parametrize("path,empty", PAUSED.items())
def test_paused_panel_says_so(client, path, empty):
    body = client.get(f"/api/v1/{path}").json()
    assert body["status"] == "not_available"
    assert body["reason"]
    assert {k: body[k] for k in empty} == empty

def test_empty_lists_keep_their_names(client):
    assert client.get("/api/v1/incidents").json()["incidents"] == []
    assert client.get("/api/v1/oil-gas/risk").json()["risk_scores"] == []
    assert client.get("/api/v1/timeline").json()["events"] == []

@pytest.mark.parametrize("path", ["incidents/{}", "incidents/{}/forecast",
                                  "incidents/{}/risk", "forecast/trajectory/{}"])
def test_old_demo_incident_is_gone(client, path):
    url = "/api/v1/" + path.format("SPILL_2026_001_BAKU_HARBOR")
    assert client.get(url).status_code == 404

def test_detection_does_not_invent_oil(client):
    r = client.post("/api/v1/detect/segment", json={"scene_id": "ANY", "latitude": 55.75, "longitude": 37.62})
    assert r.status_code == 404
    assert r.json()["detail"] == "Image ANY has not been checked."

def test_health_makes_no_accuracy_claim(client):
    body = client.get("/api/v1/health").json()
    assert body["active_models"] == {"slick_detection": "dark-patch-3", "photo_detection": "not_available",
        "map_detection": "not_available", "drift_forecast": "not_available",
                                     "cleanup_priority": "not_available"}
    assert "IoU" not in str(body) and "streamed_checkpoints" not in body

def test_dollar_values_are_null(client):
    stats = client.get("/api/v1/stats").json()["stats"]
    assert stats["total_maintenance_savings_usd"] is None
    assert stats["total_disruption_avoided_usd"] is None
    assets = client.get("/api/v1/assets").json()["assets"]
    assert len(assets) == 21 and all(a["replacement_value_usd"] is None for a in assets)

def test_no_demo_ids_left_in_code():
    root = Path(__file__).resolve().parent.parent
    code = "".join(p.read_text(encoding="utf-8") for d in ("api", "src") for p in (root / d).rglob("*.py"))
    assert "SPILL_2026" not in code and "OBS_2026" not in code


def test_health_reports_whether_the_worker_is_alive(client, db):
    def status():
        return client.get("/api/v1/health").json()["background_scheduler"]["status"]
    now = datetime.now(timezone.utc)
    assert status() == "stopped"                 # it never ran
    db.worker_alive(now - timedelta(minutes=14))
    assert status() == "active"
    db.worker_alive(now - timedelta(minutes=16))
    assert status() == "stopped"


def test_pipelines_that_do_not_exist_are_not_listed(client):
    ids = {a["asset_id"] for a in client.get("/api/v1/assets").json()["assets"]}
    assert not ids & {"PIPE_CPC_CASPIAN", "PIPE_AKTAU_TUBE"}


def test_heatmap_keeps_every_field_name(client):
    body = client.get("/api/v1/heatmap/grid").json()
    assert body["grid_resolution"] is None and body["grid_cells"] == []
