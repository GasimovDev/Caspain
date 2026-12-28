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
    assert set(body["active_models"].values()) == {"not_available"}
    assert "IoU" not in str(body) and "streamed_checkpoints" not in body

def test_dollar_values_are_null(client):
    stats = client.get("/api/v1/stats").json()["stats"]
    assert stats["total_maintenance_savings_usd"] is None
    assert stats["total_disruption_avoided_usd"] is None
    assets = client.get("/api/v1/assets").json()["assets"]
    assert len(assets) == 21 and all(a["replacement_value_usd"] is None for a in assets)

def test_no_demo_ids_left_in_code():
    root = Path(__file__).resolve().parent.parent
    code = "".join(p.read_text(encoding="utf-8") for d in ("api", "src") for p in (root / d).rglob("*.py")
                   if p.name != "demo_records.py")  # the list of what to delete
    assert "SPILL_2026" not in code and "OBS_2026" not in code


def test_health_reports_the_real_scheduler_state(client):
    import api.app as app_module
    assert client.get("/api/v1/health").json()["background_scheduler"]["status"] == "active"
    app_module._scheduler.stop()
    assert client.get("/api/v1/health").json()["background_scheduler"]["status"] == "stopped"


def test_scheduler_starts_even_if_the_first_refresh_fails(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import api.app as app_module
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "x.db"))
    monkeypatch.setattr(app_module, "_db", None)

    def broken():
        raise RuntimeError("disk full")

    monkeypatch.setattr(app_module, "_run_refresh", broken)
    with TestClient(app_module.app) as c:
        assert c.get("/api/v1/health").json()["background_scheduler"]["status"] == "active"


def test_pipelines_that_do_not_exist_are_not_listed(client):
    ids = {a["asset_id"] for a in client.get("/api/v1/assets").json()["assets"]}
    assert not ids & {"PIPE_CPC_CASPIAN", "PIPE_AKTAU_TUBE"}


def test_heatmap_keeps_every_field_name(client):
    body = client.get("/api/v1/heatmap/grid").json()
    assert body["grid_resolution"] is None and body["grid_cells"] == []
