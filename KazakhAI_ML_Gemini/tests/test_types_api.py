"""What the API says about photos, daily maps, and the likely type of a find."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.detection.check import CheckResult, PossibleSlick
from src.images.catalogue import CatalogueImage
from src.images.files import SavedFile
from tests_support import PNG, store_image

ANNA = "anna-key-0123456789-abc"
NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
SQUARE = {"type": "MultiPolygon", "coordinates": [[[[50, 40], [50.1, 40], [50.1, 40.1], [50, 40.1], [50, 40]]]]}
REASONS = ["Chlorophyll here is 6 times higher than normal for December (31 mg/m3).", "The water is 9 \u00b0C."]


def find(kind, confidence="medium"):
    return PossibleSlick(outline=SQUARE, centre_lat=40.05, centre_lon=50.05, area_km2=90.0, length_km=14.0, contrast_db=None,
                         wind_ms=None, score=100, picture=PNG, likely_type=kind, type_confidence=confidence, type_reasons=REASONS)


@pytest.fixture
def api(client, db, monkeypatch):
    monkeypatch.setenv("REVIEWER_KEYS", f"anna:{ANNA}")

    def add(source, name, moment, *finds, platform="sentinel-3"):
        db.add_images([CatalogueImage(image_id=name, platform=platform, captured_at=moment, capture_ended_at=moment,
                                      published_at=None, orbit_direction="descending", relative_orbit=None, footprint=SQUARE,
                                      sea_area_km2=5000.0)], source)
        db.image_read(db.claim_image(NOW, source=source), SavedFile(f"{source}/{name}.tif", "ab" * 32, 9000), 8.5,
                      CheckResult("possible_slicks" if finds else "nothing_found", 0.8, {"clouds": 0.2}, None, None, None,
                                  "colour-map-2", list(finds)), NOW)
        return db.patches_of(name)[0]["patch_id"] if finds else None

    def say(number, answer, **more):
        return client.post(f"/api/v1/candidates/{number}/review", json={"answer": answer, **more}, headers={"X-API-Key": ANNA})
    return SimpleNamespace(add=add, say=say, get=lambda path: client.get(f"/api/v1/{path}").json())


def test_a_find_tells_its_likely_type_and_why(api):
    api.add("map", "S3-2026-12-28", NOW, find("algae"))
    (listed,) = api.get("candidates")["candidates"]
    assert (listed["source"], listed["likely_type"], listed["type_confidence"], listed["type_reasons"]) == (
        "map", "algae", "medium", REASONS)
    assert (listed["contrast_db"], listed["wind_ms"], listed["detector_tested"]) == (None, None, True)
    single = api.get(f"candidates/{listed['patch_id']}")["candidate"]
    assert single["likely_type"] == "algae" and single["outline"] == SQUARE


@pytest.mark.parametrize("answer, name, kind", [
    ("algae", "ALGAE", "algal_bloom"), ("muddy_water", "MUD", "river_sediment"), ("oil", "SLICK", "oil_hydrocarbon")])
def test_the_answer_of_a_person_names_the_incident(api, answer, name, kind):
    number = api.add("map", "S3-2026-12-28", NOW, find("algae"))
    incident = api.say(number, answer).json()["incident"]
    assert (incident["incident_id"], incident["pollution_type"]) == (f"{name}-20261228-{number}", kind)
    assert [row["patch_id"] for row in api.get(f"candidates?state={answer}")["candidates"]] == [number]
    assert [row["incident_id"] for row in api.get(f"incidents?type={kind}")["incidents"]] == [incident["incident_id"]]
    assert api.get("stats")["stats"][f"candidates_{answer}"] == 1


def test_images_stay_radar_images(api, db):
    store_image(db, "RADAR", NOW)
    api.add("map", "S3-2026-12-28", NOW, find("algae"))
    assert [image["image_id"] for image in api.get("images")["images"]] == ["RADAR"]
    assert [row["platform"] for row in api.get("satellites")["satellites"]] == ["sentinel-1a"]
    one = api.get("images/S3-2026-12-28")
    assert one["image"]["platform"] == "sentinel-3" and one["image"]["check"]["left_out"] == {"clouds": 0.2}
    assert one["image"]["checked_for_oil"] is False and one["image"]["detector_tested"] is True      # a map cannot show oil
    assert one["possible_slicks"][0]["likely_type"] == "algae"


def test_health_says_which_ai_runs_and_how_fresh_the_data_is(api, db):
    nothing = {"last_captured_at": None, "waiting": 0, "failed": 0}
    db.worker_alive(NOW)
    health = api.get("health")
    assert (health["photos"], health["maps"]) == ({"status": "off", **nothing}, {"status": "off", **nothing})
    assert health["active_models"] == {"slick_detection": "dark-patch-3", "photo_detection": "not_available",
                                       "map_detection": "not_available", "drift_forecast": "not_available",
                                       "cleanup_priority": "not_available"}
    api.add("map", "S3-2026-12-28", NOW - timedelta(hours=5), find("algae"))
    db.worker_alive(NOW, True, True, True, {"radar": "radar-net-1", "photo": "photo-net-1"})
    health = api.get("health")
    assert health["photos"] == {"status": "on", **nothing}
    assert health["maps"]["status"] == "on"
    assert datetime.fromisoformat(health["maps"]["last_captured_at"]) == NOW - timedelta(hours=5)
    assert list(health["active_models"].values())[:3] == ["dark-patch-3 with radar-net-1", "photo-net-1", "colour-map-2"]
    assert health["images"]["last_stored"] is None
