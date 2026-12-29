from datetime import datetime, timedelta, timezone

import pytest

from src.detection.check import CheckResult, PossibleSlick
from src.detection.detector import DETECTOR
from src.images.catalogue import CatalogueImage
from src.images.files import SavedFile
from src.images.radar import FetchResult
from tests_support import PNG

DAY = datetime(2025, 8, 16, tzinfo=timezone.utc)
NOW = datetime.now(timezone.utc)

def add(db, name, captured):
    db.add_images([CatalogueImage(
        image_id=name, platform="sentinel-1a", captured_at=captured, capture_ended_at=captured + timedelta(seconds=25),
        published_at=captured + timedelta(hours=3), orbit_direction="descending", relative_orbit=79,
        footprint={"type": "Polygon", "coordinates": []}, sea_area_km2=25369.9)])

@pytest.fixture
def images(client, db):
    """One stored, one given up, one waiting, taken a day apart."""
    add(db, "STORED", DAY)
    db.image_stored(db.claim_image(NOW), SavedFile("radar/2025/08/STORED.tif", "ab" * 32, 12_345_678),
                    FetchResult(units_spent=60.4801, valid_share=0.97), NOW)
    add(db, "FAILED", DAY + timedelta(days=1))
    for attempt in range(5):
        db.image_failed(db.claim_image(NOW + timedelta(days=attempt * 2)), "No radar data returned.", 1.0, NOW)
    add(db, "WAITING", DAY + timedelta(days=2))
    return client

def names(answer):
    assert answer.status_code == 200
    body = answer.json()
    assert body["status"] == "success" and body["data_type"] == "radar_images"
    assert body["count"] == len(body["images"])
    return [i["image_id"] for i in body["images"]]

def test_no_images_yet(client):
    assert names(client.get("/api/v1/images")) == []

def test_newest_image_comes_first(images):
    assert names(images.get("/api/v1/images")) == ["WAITING", "FAILED", "STORED"]
    assert names(images.get("/api/v1/images?limit=1")) == ["WAITING"]

@pytest.mark.parametrize("query,expected", [
    ("status=stored", ["STORED"]), ("status=failed", ["FAILED"]), ("status=fetching", []),
    ("from=2025-08-17", ["WAITING", "FAILED"]), ("to=2025-08-17", ["STORED"]),
    ("from=2025-08-16&to=2025-08-18", ["FAILED", "STORED"]),
    ("from=2025-08-17T04:00:00%2B04:00", ["WAITING", "FAILED"]),
    ("from=2025-08-17T00:00:01Z&status=failed", [])])
def test_filters(images, query, expected):
    assert names(images.get(f"/api/v1/images?{query}")) == expected

@pytest.mark.parametrize("query", ["status=unknown", "limit=0", "limit=1001", "from=yesterday"])
def test_wrong_filter_is_refused(images, query):
    assert images.get(f"/api/v1/images?{query}").status_code == 422

def test_stored_image(images):
    body = images.get("/api/v1/images/STORED").json()
    assert body["status"] == "success"
    image = body["image"]
    assert set(image) == {"image_id", "platform", "captured_at", "published_at", "stored_at", "status", "reason",
                          "sea_area_km2", "valid_share", "checked_for_oil", "check", "detector_tested"}
    assert datetime.fromisoformat(image["captured_at"]) == DAY
    assert datetime.fromisoformat(image["stored_at"]) == NOW
    assert (image["status"], image["reason"], image["valid_share"]) == ("stored", None, 0.97)
    assert image["checked_for_oil"] is False
    assert image == images.get("/api/v1/images?status=stored").json()["images"][0]

def test_image_that_was_given_up_says_why(images):
    image = images.get("/api/v1/images/FAILED").json()["image"]
    assert (image["status"], image["reason"], image["stored_at"]) == ("failed", "No radar data returned.", None)

def test_unknown_image_is_404(images):
    answer = images.get("/api/v1/images/NONE")
    assert answer.status_code == 404 and answer.json()["detail"] == "Image NONE not found."

def test_health_sums_up_the_images(images, db):
    db.worker_problem("Monthly Copernicus quota reached.", NOW)
    db.search_done(NOW)
    summary = images.get("/api/v1/health").json()["images"]
    assert summary["last_stored"]["image_id"] == "STORED"
    assert datetime.fromisoformat(summary["last_stored"]["captured_at"]) == DAY
    assert (summary["waiting"], summary["failed"]) == (1, 1)
    assert (summary["units_this_month"], summary["units_limit"]) == (65.5, 9000)
    assert datetime.fromisoformat(summary["last_search_at"]) == NOW
    assert summary["last_error"]["message"] == "Monthly Copernicus quota reached."
    assert datetime.fromisoformat(summary["last_error"]["at"]) == NOW

def test_health_before_the_first_image(client):
    summary = client.get("/api/v1/health").json()["images"]
    assert summary["last_stored"] is None and summary["last_error"] is None and summary["waiting"] == 0

def test_stats_count_stored_images(images):
    assert images.get("/api/v1/stats").json()["stats"]["radar_images"] == 1

OUTLINE = {"type": "MultiPolygon", "coordinates": [[[[51.0, 42.0], [51.1, 42.0], [51.1, 42.1], [51.0, 42.0]]]]}

def result(name, scores=()):
    return CheckResult(
        result=name, checkable_share=0.55, left_out={"shore": 0.02, "ice": 0.0, "wind": 0.0, "calm_water": 0.4,
                                                                "no_data": 0.03},
        wind_low_ms=3.1, wind_high_ms=5.2, weather_source="NOAA GFS, run of 2025-08-16 00:00 UTC, hour 3",
        detector="test-1", patches=[PossibleSlick(outline=OUTLINE, centre_lat=42.05, centre_lon=51.05, area_km2=27.8,
                                                  length_km=26.0, contrast_db=3.5, wind_ms=4.5, score=score,
                                                  picture=PNG)
                                    for score in scores])

@pytest.fixture
def checked(client, db):
    """Stored images a day apart: with patches, empty, hard to judge, given up, and still waiting."""
    from tests_support import store_image
    for day, name in enumerate(("SLICKS", "NOTHING", "UNSURE", "BROKEN", "NEW")):
        store_image(db, name, DAY + timedelta(days=day))
        if name == "BROKEN":
            for hours in (0, 1, 3):
                db.check_failed(db.claim_check(NOW + timedelta(hours=hours)), "The stored file has changed.", NOW)
        elif name != "NEW":
            found = {"SLICKS": result("possible_slicks", (40, 89)), "NOTHING": result("nothing_found"),
                     "UNSURE": result("not_reliable")}[name]
            db.check_done(db.claim_check(NOW), found, NOW)
    return client

def get(client, name):
    return client.get(f"/api/v1/images/{name}").json()

def test_image_with_possible_slicks(checked):
    body = get(checked, "SLICKS")
    assert body["image"]["checked_for_oil"] is True
    check = body["image"]["check"]
    assert datetime.fromisoformat(check.pop("checked_at")) == NOW
    assert check == {
        "state": "done", "result": "possible_slicks", "reason": None, "possible_slick_count": 2,
        "checkable_share": 0.55,
        "left_out": {"shore": 0.02, "ice": 0.0, "wind": 0.0, "calm_water": 0.4, "no_data": 0.03},
        "wind_low_ms": 3.1, "wind_high_ms": 5.2, "weather_source": "NOAA GFS, run of 2025-08-16 00:00 UTC, hour 3",
        "detector": "test-1"}
    first, second = body["possible_slicks"]
    assert (first["score"], second["score"]) == (89, 40) and isinstance(first.pop("patch_id"), int)
    assert first == {"outline": OUTLINE, "centre_lat": 42.05, "centre_lon": 51.05, "area_km2": 27.8, "length_km": 26.0,
                     "contrast_db": 3.5, "wind_ms": 4.5, "score": 89, "state": "waiting", "incident_id": None,
                     "likely_type": "unknown", "type_confidence": None, "type_reasons": [], "network_agrees": None}

@pytest.mark.parametrize("name,expected", [("NOTHING", "nothing_found"), ("UNSURE", "not_reliable")])
def test_image_without_possible_slicks(checked, name, expected):
    body = get(checked, name)
    assert body["image"]["checked_for_oil"] is True and body["possible_slicks"] == []
    check = body["image"]["check"]
    assert (check["state"], check["result"], check["possible_slick_count"]) == ("done", expected, 0)

def test_check_that_was_given_up_says_why(checked):
    body = get(checked, "BROKEN")
    assert body["image"]["checked_for_oil"] is False and body["possible_slicks"] is None
    assert body["image"]["reason"] is None               # the download went well
    check = body["image"]["check"]
    assert (check["state"], check["result"], check["reason"]) == ("failed", "failed", "The stored file has changed.")
    assert check["possible_slick_count"] is None and check["checkable_share"] is None

def test_image_that_was_not_checked_yet(checked):
    body = get(checked, "NEW")
    assert body["image"]["checked_for_oil"] is False and body["possible_slicks"] is None
    check = body["image"]["check"]
    assert check.pop("state") == "waiting" and set(check.values()) == {None}

def test_image_that_is_not_stored_has_no_check(images):
    body = get(images, "WAITING")
    assert body["image"]["check"] is None and body["possible_slicks"] is None

def test_list_tells_the_same_as_one_image(checked):
    listed = checked.get("/api/v1/images").json()["images"]
    assert len(listed) == 5 and all(image == get(checked, image["image_id"])["image"] for image in listed)

@pytest.mark.parametrize("query,expected", [
    ("result=possible_slicks", ["SLICKS"]), ("result=nothing_found", ["NOTHING"]), ("result=not_reliable", ["UNSURE"]),
    ("result=failed", ["BROKEN"]), ("result=nothing_found&to=2025-08-17", []),
    ("result=failed&status=stored", ["BROKEN"]), ("status=failed", [])])
def test_filter_by_result(checked, query, expected):
    assert names(checked.get(f"/api/v1/images?{query}")) == expected

def test_result_of_an_image_that_waits_again_is_not_shown(checked, db):
    db._run("UPDATE image_checks SET state = 'waiting' WHERE image_id = 'SLICKS'")
    body = get(checked, "SLICKS")
    assert body["image"]["checked_for_oil"] is False and body["possible_slicks"] is None
    assert body["image"]["check"]["result"] is None and names(checked.get("/api/v1/images?result=possible_slicks")) == []
    assert checked.get("/api/v1/stats").json()["stats"]["possible_slicks"] == 0

def test_unknown_result_is_refused(images):
    assert images.get("/api/v1/images?result=clean").status_code == 422

def test_segment_answers_with_the_stored_result(checked):
    answer = checked.post("/api/v1/detect/segment", json={"scene_id": "SLICKS"})
    assert answer.status_code == 200 and answer.json() == get(checked, "SLICKS")
    assert checked.post("/api/v1/detect/segment", json={"scene_id": "NOTHING"}).json()["possible_slicks"] == []

@pytest.mark.parametrize("name", ["NEW", "BROKEN", "UNKNOWN"])
def test_segment_has_nothing_for_an_unchecked_image(checked, name):
    answer = checked.post("/api/v1/detect/segment", json={"scene_id": name})
    assert answer.status_code == 404 and answer.json()["detail"] == f"Image {name} has not been checked."

def test_health_and_stats_count_the_checks(checked):
    stats = checked.get("/api/v1/stats").json()["stats"]
    assert (stats["images_checked"], stats["checks_waiting"], stats["checks_failed"], stats["possible_slicks"]) == (3, 1, 1, 2)
    health = checked.get("/api/v1/health").json()
    assert health["database_counts"] == stats and health["active_models"]["slick_detection"] == DETECTOR

def test_possible_slick_is_no_incident(checked):
    assert checked.get("/api/v1/incidents").json()["incidents"] == []
    assert checked.get("/api/v1/stats").json()["stats"]["incidents"] == 0

def test_no_answer_calls_the_sea_clean(checked):
    pages = ["images", "health", "stats", "incidents", "timeline", *(f"images/{n}" for n in ("NOTHING", "UNSURE", "NEW"))]
    text = "".join(checked.get(f"/api/v1/{page}").text for page in pages).replace("cleanup_priority", "")
    assert "clean" not in text.lower()

def test_inner_details_stay_inside(images, database_url):
    pages = ["/api/v1/images", "/api/v1/images/STORED", "/api/v1/health", "/api/v1/stats", "/api/v1"]
    text = "".join(images.get(page).text for page in pages)
    for detail in ("radar/2025", "abab", "12345678", "file_key", "attempts", "test-admin-key", "caspian_test"):
        assert detail not in text
