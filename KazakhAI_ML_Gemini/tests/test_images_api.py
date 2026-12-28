from datetime import datetime, timedelta, timezone

import pytest

from src.images.catalogue import CatalogueImage
from src.images.files import SavedFile
from src.images.radar import FetchResult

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
                          "sea_area_km2", "valid_share", "checked_for_oil"}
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

def test_inner_details_stay_inside(images, database_url):
    pages = ["/api/v1/images", "/api/v1/images/STORED", "/api/v1/health", "/api/v1/stats", "/api/v1"]
    text = "".join(images.get(page).text for page in pages)
    for detail in ("radar/2025", "abab", "12345678", "file_key", "attempts", "test-admin-key", "caspian_test"):
        assert detail not in text
