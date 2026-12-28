"""The queue of images to look through, and what was found."""
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

import src.storage.db as db_module
from src.detection.check import CheckResult, PossibleSlick
from src.images.catalogue import CatalogueImage
from src.images.files import SavedFile
from src.images.radar import FetchResult
from src.storage.db import Database

NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
MINUTE, HOUR = timedelta(minutes=1), timedelta(hours=1)
OUTLINE = {"type": "MultiPolygon", "coordinates": [[[[51.0, 42.0], [51.1, 42.0], [51.1, 42.1], [51.0, 42.0]]]]}

def store(db, name, captured=NOW - 3 * HOUR):
    """An image that was found and downloaded."""
    db.add_images([CatalogueImage(
        image_id=name, platform="sentinel-1a", captured_at=captured, capture_ended_at=captured + 25 * MINUTE / 60,
        published_at=captured + HOUR, orbit_direction="descending", relative_orbit=79,
        footprint={"type": "Polygon", "coordinates": []}, sea_area_km2=25369.9)])
    db.image_stored(db.claim_image(NOW), SavedFile(f"radar/{name}.tif", "ab" * 32, 12_345_678),
                    FetchResult(units_spent=60.0, valid_share=0.97), NOW)

def slick(score=70, area_km2=4.5):
    return PossibleSlick(outline=OUTLINE, centre_lat=42.05, centre_lon=51.05, area_km2=area_km2, length_km=9.1,
                         contrast_db=3.2, wind_ms=4.4, score=score)

def outcome(*slicks, result="possible_slicks"):
    return CheckResult(result=result, checkable_share=0.8, left_out={"shore": 0.05, "ice": 0.0, "wind": 0.0,
                       "calm_water": 0.15}, wind_low_ms=2.5, wind_high_ms=7.5, weather_source="a weather model",
                       detector="test-1", patches=list(slicks))

def test_stored_image_waits_for_its_check(db):
    assert db.claim_check(NOW) is None and db.count_checks() == {}
    store(db, "A")
    assert db.count_checks() == {"waiting": 1}
    check = db.claim_check(NOW)
    assert (check["image_id"], check["file_key"], check["file_sha256"]) == ("A", "radar/A.tif", "ab" * 32)
    assert check["captured_at"] == NOW - 3 * HOUR
    assert db.count_checks() == {"checking": 1} and db.claim_check(NOW) is None

def test_image_that_is_not_stored_is_not_checked(db):
    store(db, "A")
    db._run("UPDATE images SET status = 'waiting'")
    db._run("DELETE FROM image_checks")
    db.recover_stuck(NOW)
    assert db.count_checks() == {}

def test_late_download_does_not_start_a_check(db):
    store(db, "A")
    db._run("DELETE FROM image_checks")
    late = {"image_id": "A", "attempts": 7}
    db.image_stored(late, SavedFile("x", "x", 1), FetchResult(units_spent=1, valid_share=1), NOW)
    assert db.count_checks() == {}

def test_images_from_before_this_version_get_their_check(database_url, monkeypatch, tmp_path):
    first = db_module.MIGRATIONS / "001_start.sql"
    (tmp_path / first.name).write_text(first.read_text())
    db = Database(database_url)
    with monkeypatch.context() as old:
        old.setattr(db_module, "MIGRATIONS", tmp_path)
        db.migrate()
        with db.transaction() as conn:
            for name, status in (("STORED", "stored"), ("FAILED", "failed")):
                conn.execute("INSERT INTO images (image_id, platform, captured_at, capture_ended_at, footprint, "
                             "sea_area_km2, status, file_key, file_sha256, stored_at) VALUES "
                             "(%s, 'x', now(), now(), '{}', 1, %s, 'k', 'c', now())", (name, status))
    assert db.migrate() == ["002_checks.sql"]
    assert db.count_checks() == {"waiting": 1} and db.claim_check(NOW)["image_id"] == "STORED"
    db.close()

def test_image_stored_by_an_older_worker_is_not_forgotten(db):
    store(db, "A")
    db._run("DELETE FROM image_checks")      # what a worker of the version before would leave
    db.recover_stuck(NOW)
    assert db.count_checks() == {"waiting": 1}

def test_newest_image_is_checked_first(db):
    for name, age in (("OLD", 9), ("NEW", 3), ("MIDDLE", 6)):
        store(db, name, NOW - age * HOUR)
    assert [db.claim_check(NOW)["image_id"] for _ in range(3)] == ["NEW", "MIDDLE", "OLD"]

def test_two_workers_never_get_the_same_check(db, database_url):
    store(db, "A")
    store(db, "B")
    other = Database(database_url)
    with db.transaction():
        first = db.claim_check(NOW)["image_id"]
        assert {first, other.claim_check(NOW)["image_id"]} == {"A", "B"}
        assert other.claim_check(NOW) is None
    other.close()

def test_only_images_of_a_period(db):
    store(db, "OLD", NOW - 50 * HOUR)
    store(db, "NEW")
    period = (NOW - 60 * HOUR, NOW - 40 * HOUR)
    assert db.claim_check(NOW, period)["image_id"] == "OLD" and db.claim_check(NOW, period) is None
    assert db.count_checks(period) == {"checking": 1}

def test_result_and_patches_are_kept(db):
    store(db, "A")
    db.check_done(db.claim_check(NOW), outcome(slick(40), slick(90, area_km2=27.8)), NOW + MINUTE)
    assert db.count_checks() == {"done": 1}
    best, second = db.patches_of("A")
    assert (best["score"], best["area_km2"], best["outline"]) == (90, 27.8, OUTLINE) and second["score"] == 40
    assert (best["centre_lat"], best["centre_lon"], best["wind_ms"], best["contrast_db"], best["length_km"]) == (
        42.05, 51.05, 4.4, 3.2, 9.1)
    row = db._one("SELECT * FROM image_checks")
    assert (row["result"], row["checkable_share"], row["left_out"]["calm_water"]) == ("possible_slicks", 0.8, 0.15)
    assert (row["wind_low_ms"], row["wind_high_ms"], row["weather_source"]) == (2.5, 7.5, "a weather model")
    assert row["detector"] == "test-1" and row["checked_at"] == NOW + MINUTE and row["last_error"] is None

def test_second_check_replaces_the_patches(db):
    store(db, "A")
    db.check_done(db.claim_check(NOW), outcome(slick(), slick()), NOW)
    before = {patch["patch_id"] for patch in db.patches_of("A")}
    db._run("UPDATE image_checks SET state = 'waiting', attempts = 0")
    db.check_done(db.claim_check(NOW), outcome(slick(55)), NOW)
    (patch,) = db.patches_of("A")
    assert patch["score"] == 55 and patch["patch_id"] not in before      # a number never means another patch

def test_result_is_kept_whole_or_not_at_all(db):
    store(db, "A")
    check = db.claim_check(NOW)
    broken = slick()
    object.__setattr__(broken, "area_km2", None)
    with pytest.raises(psycopg.errors.NotNullViolation):
        db.check_done(check, outcome(slick(), broken), NOW)
    assert db.count_checks() == {"checking": 1} and db.patches_of("A") == []

def test_failed_check_is_tried_three_times(db):
    store(db, "A")
    now = NOW
    for wait in (10 * MINUTE, HOUR):
        assert db.check_failed(db.claim_check(now), "The file is damaged", now) is False
        assert db.claim_check(now + wait - MINUTE) is None
        now += wait
    assert db.check_failed(db.claim_check(now), "The file is damaged", now) is True
    assert db.count_checks() == {"failed": 1} and db.claim_check(now + 99 * HOUR) is None
    assert db._one("SELECT last_error FROM image_checks")["last_error"] == "The file is damaged"

def test_postponed_check_uses_up_no_attempt(db):
    store(db, "A")
    now = NOW
    for _ in range(47):
        assert db.check_postponed(db.claim_check(now), "No weather yet", now) is False
        assert db.claim_check(now + 59 * MINUTE) is None
        now += HOUR
    db.check_done(db.claim_check(now), outcome(result="nothing_found"), now)
    assert db.count_checks() == {"done": 1} and db._one("SELECT last_error FROM image_checks")["last_error"] is None

def test_postponed_check_is_given_up_after_two_days(db):
    store(db, "A", NOW - 500 * HOUR)       # the two days begin when the weather was first missed
    now, hours = NOW, 0
    while not db.check_postponed(db.claim_check(now), "No weather yet", now):
        now, hours = now + HOUR, hours + 1
    assert hours == 48 and db.count_checks() == {"failed": 1}

def test_stopped_check_goes_back_right_away(db):
    store(db, "A")
    check = db.claim_check(NOW)
    db.release_check(check)
    again = db.claim_check(NOW)
    assert again["check_attempts"] == check["check_attempts"] == 1

def test_dead_worker_gives_its_check_back(db):
    store(db, "A")
    now = NOW
    for attempt in range(1, 4):
        assert db.claim_check(now)["check_attempts"] == attempt
        db.recover_stuck(now + 59 * MINUTE)
        assert db.count_checks() == {"checking": 1}
        now += 61 * MINUTE
        db.recover_stuck(now)
    assert db.count_checks() == {"failed": 1}
    assert db._one("SELECT last_error FROM image_checks")["last_error"] == "The check was interrupted 3 times."

def test_late_result_of_a_replaced_check_is_ignored(db):
    store(db, "A")
    late = db.claim_check(NOW)
    db.recover_stuck(NOW + 2 * HOUR)
    db.check_done(db.claim_check(NOW + 2 * HOUR), outcome(slick(80)), NOW + 2 * HOUR)
    db.check_done(late, outcome(slick(10), slick(20)), NOW + 3 * HOUR)
    db.check_failed(late, "too late", NOW + 3 * HOUR)
    db.check_postponed(late, "too late", NOW + 3 * HOUR)
    db.release_check(late)
    assert [patch["score"] for patch in db.patches_of("A")] == [80] and db.count_checks() == {"done": 1}

def test_failed_checks_of_a_period_get_new_attempts(db):
    store(db, "OLD", NOW - 50 * HOUR)
    store(db, "NEW")
    db._run("UPDATE image_checks SET state = 'failed', attempts = 3")
    db.retry_failed(NOW - 60 * HOUR, NOW - 40 * HOUR)
    check = db.claim_check(NOW)
    assert (check["image_id"], check["check_attempts"]) == ("OLD", 1) and db.claim_check(NOW) is None
