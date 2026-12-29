"""Confirmed slicks in the addresses that existed before."""
import pytest

from test_candidates_api import ANNA, PASS, finds, say  # noqa: F401  (finds is a fixture)
from test_images_api import OUTLINE

NOT_MEASURED = ("toxicity_score", "severity_index", "detection_confidence", "priority_score", "urgency_classification",
                "coastline_distance_m", "population_density_sqkm", "in_protected_ecosystem_zone",
                "economic_impact_estimate_usd", "forecast_spread_rate_km2_day", "priority_factors")

@pytest.fixture
def slick(finds):  # noqa: F811
    """One incident of two pieces, 28 and 16 km²."""
    a, _, c, _ = finds.finds
    finds.name = say(finds, a, "oil").json()["incident"]["incident_id"]
    say(finds, c, "oil", incident_id=finds.name)
    return finds

def ids(client, query=""):
    answer = client.get(f"/api/v1/incidents{query}")
    assert answer.status_code == 200
    body = answer.json()
    assert body["returned"] == len(body["incidents"])
    return [incident["incident_id"] for incident in body["incidents"]]

def test_what_nobody_measured_is_null(slick):
    (incident,) = slick.get("/api/v1/incidents").json()["incidents"]
    assert {key for key, value in incident.items() if value is None} == set(NOT_MEASURED)
    assert (incident["size_km2"], incident["location_name"], incident["pollution_type"]) == (
        44.0, "42.00 N, 51.00 E", "oil_hydrocarbon")

def test_detail_shows_the_pieces(slick):
    body = slick.get(f"/api/v1/incidents/{slick.name}").json()
    a, _, c, _ = slick.finds
    assert [piece["patch_id"] for piece in body["pieces"]] == [a, c]         # the largest first
    assert all(piece["outline"] == OUTLINE and piece["incident_id"] == slick.name for piece in body["pieces"])
    assert set(body["pieces"][0]) == set(slick.get(f"/api/v1/candidates/{a}").json()["candidate"])
    assert (body["forecasts"], body["risk_scores"], body["energy_impact"]) == ([], [], [])

@pytest.mark.parametrize("query,shown", [
    ("", True), ("?status=active", True), ("?status=ACTIVE", True), ("?status=past", False), ("?status=withdrawn", False),
    ("?type=oil_hydrocarbon", True), ("?type=river_sediment", False), ("?min_priority=0", True), ("?min_priority=1", False),
    ("?max_priority=50", True), ("?limit=1", True)])
def test_old_filters_with_empty_fields(slick, query, shown):
    assert ids(slick, query) == ([slick.name] if shown else [])

def test_old_addresses_answer_with_an_incident(slick):
    for page in ("", "/", "health", "stats", "incidents/index", f"incidents/{slick.name}", "energy-impact", "oil-gas/risk",
                 "timeline", f"timeline?incident_id={slick.name}", "images/NORTH", "heatmap/grid", "trends", "anomalies"):
        assert slick.get(f"/api/v1/{page}".rstrip("/")).status_code == 200, page
    assert slick.get("/api/v1/incidents/index").json()["total_active_incidents"] == 1
    assert slick.get("/api/v1/oil-gas/risk").json()["risk_scores"] == []     # there is no forecast yet
    assert slick.get("/api/v1/timeline").json()["events"] == []
    for page in ("forecast", "risk"):
        assert slick.get(f"/api/v1/incidents/{slick.name}/{page}").status_code == 404
    assert slick.get(f"/api/v1/forecast/trajectory/{slick.name}").status_code == 404

def test_hourly_refresh_with_an_incident(slick, db):
    from src.pipeline.bootstrap import run_full_refresh
    assert run_full_refresh(db)["risk"]["incidents_scored"] == 0
    assert ids(slick) == [slick.name]

def test_withdrawn_incident(slick):
    a, _, c, _ = slick.finds
    say(slick, a, "not_oil"), say(slick, c, "unsure")
    assert ids(slick) == [] and ids(slick, "?status=active") == [] and ids(slick, "?status=withdrawn") == [slick.name]
    body = slick.get(f"/api/v1/incidents/{slick.name}").json()
    assert body["incident"]["status"] == "withdrawn" and body["pieces"] == []
    stats = slick.get("/api/v1/stats").json()["stats"]
    assert stats["incidents"] == 0 and stats["incidents_by_type"] == {}
    assert slick.get("/api/v1/incidents/index").json()["incidents"] == []

def test_past_incident(finds, db):  # noqa: F811
    *_, old = finds.finds                      # its image is nine days old
    name = say(finds, old, "oil").json()["incident"]["incident_id"]
    assert ids(finds) == ids(finds, "?status=past") == [name] and ids(finds, "?status=active") == []
    assert finds.get("/api/v1/incidents/index").json()["total_active_incidents"] == 0
