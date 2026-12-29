"""Photos, daily maps and the likely type of a find in the database, and one incident for what several of them see."""
import shutil
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

import src.storage.db as db_module
from src.detection.kind import Kind
from src.images.catalogue import CatalogueImage
from src.images.files import SavedFile
from src.review import review
from src.storage.db import Database
from test_checks_storage import HOUR, NOW, OUTLINE, outcome, slick
from test_review import everything, refused, say
from test_reviews_storage import found, numbers
from tests_support import PNG

DAY = timedelta(days=1)
FILE = SavedFile("photo/x.tif", "ab" * 32, 1000)
ELSEWHERE = {"type": "MultiPolygon", "coordinates": [[[[52.0, 43.0], [52.1, 43.0], [52.1, 43.1], [52.0, 43.0]]]]}


def seen(kind="algae", outline=OUTLINE, **other):
    return replace(slick(), contrast_db=None, wind_ms=None, outline=outline, likely_type=kind,
                   type_confidence="medium", type_reasons=["Because."], **other)


def read(db, name, source, *finds, captured=NOW - 3 * HOUR, platform=None):
    """A photo or a map that came in with these finds."""
    platform = platform or {"photo": "sentinel-2b", "map": "sentinel-3"}[source]
    assert db.add_images([CatalogueImage(name, platform, captured, captured, None, None, None, OUTLINE, 900.0)], source) == 1
    image = db.claim_image(NOW, source=source)
    result = replace(outcome(*finds), wind_low_ms=None, wind_high_ms=None, weather_source=None)
    db.image_read(image, FILE, 4.0, result, NOW)
    return [patch["patch_id"] for patch in db.patches_of(name)]


def test_a_photo_comes_in_with_its_finds(db):
    (patch,) = read(db, "P", "photo", seen("algae"))
    find = db.candidate(patch)
    assert (find["source"], find["platform"], find["likely_type"], find["type_confidence"]) == (
        "photo", "sentinel-2b", "algae", "medium")
    assert find["type_reasons"] == ["Because."] and find["wind_ms"] is None and find["contrast_db"] is None
    assert db.picture_of(patch) == PNG
    image = db.image("P")
    assert (image["status"], image["check_state"], image["result"]) == ("stored", "done", "possible_slicks")
    assert (image["file_key"], image["units_spent"], image["valid_share"]) == ("photo/x.tif", 4.0, 0.8)


def test_radar_work_never_touches_photos_and_maps(db):
    db.add_images([CatalogueImage("P", "sentinel-2b", NOW - HOUR, NOW - HOUR, None, None, None, OUTLINE, 900.0)], "photo")
    assert not db.image_waiting(NOW) and db.claim_image(NOW) is None and db.count_images() == {}
    assert db.image_waiting(NOW, source="photo") and db.count_images(source="photo") == {"waiting": 1}
    read(db, "M", "map")
    assert db.claim_check(NOW) is None and db.count_checks() == {} and db.last_stored_image() is None
    assert db.last_stored_image("map")["image_id"] == "M"
    assert db.images(None, None, None, 10) == [] and db.satellites() == []
    stats = db.stats()
    assert (stats["radar_images"], stats["colour_photos"], stats["daily_maps"], stats["images_checked"]) == (0, 0, 1, 0)
    assert db.units_this_month(NOW) == 4.0          # but they share the monthly quota


def test_a_late_answer_of_an_old_attempt_changes_nothing(db):
    db.add_images([CatalogueImage("P", "sentinel-2b", NOW - HOUR, NOW - HOUR, None, None, None, OUTLINE, 900.0)], "photo")
    old = db.claim_image(NOW, source="photo")
    db.release_image(old, 0)
    db.claim_image(NOW, source="photo")
    db.claim_image(NOW + 2 * HOUR, source="photo")
    db.image_read({**old, "attempts": 7}, FILE, 0, outcome(seen()), NOW)
    assert db.image("P")["status"] == "fetching" and db.candidates("all") == []


def test_a_bloom_that_lasts_is_one_find(db):
    """Expected: the newest map replaces the find, until somebody has answered. A week later it is asked again."""
    (first,) = read(db, "M1", "map", seen(), captured=NOW - 9 * DAY)
    (second,) = read(db, "M2", "map", seen(), captured=NOW - 8 * DAY)
    assert numbers(db.candidates()) == [second] and first != second
    say(db, second, "algae")
    assert read(db, "M3", "map", seen(), captured=NOW - 5 * DAY) == []
    assert len(read(db, "M4", "map", seen(), seen("muddy_water"), seen(outline=ELSEWHERE), captured=NOW - 4 * DAY)) == 2
    assert len(read(db, "M5", "map", seen(), captured=NOW - HOUR)) == 1


def test_a_bloom_that_grows_is_asked_again(db):
    """Expected: the answer about 25 km2 does not hide a bloom that is twice as large the next day."""
    (small,) = read(db, "M1", "map", seen(area_km2=25.0), captured=NOW - 4 * DAY)
    say(db, small, "algae")
    assert read(db, "M2", "map", seen(area_km2=45.0), captured=NOW - 3 * DAY) == []
    (large,) = read(db, "M3", "map", seen(area_km2=50.0), captured=NOW - 2 * DAY)
    (larger,) = read(db, "M4", "map", seen(area_km2=900.0), captured=NOW - DAY)
    assert numbers(db.candidates()) == [larger] and large != larger
    say(db, larger, "not_oil")
    assert read(db, "M5", "map", seen(area_km2=1000.0), captured=NOW) == []


def test_a_confirmed_bloom_counts_for_the_week_in_which_it_is_not_asked_again(db):
    today = datetime.now(timezone.utc)
    (bloom,) = read(db, "M1", "map", seen(), captured=today - 6 * DAY)
    (radar,) = found(db, "A", slick(), captured=today - 6 * DAY)
    assert say(db, bloom, "algae")["incident"]["status"] == "active" and say(db, radar)["incident"]["status"] == "past"
    (older,) = read(db, "M0", "map", seen("muddy_water"), captured=today - 8 * DAY)
    assert say(db, older, "muddy_water")["incident"]["status"] == "past"


def test_photos_of_two_days_are_both_kept(db):
    read(db, "P1", "photo", seen(), captured=NOW - 2 * DAY)
    read(db, "P2", "photo", seen(), captured=NOW - DAY)
    assert len(db.candidates()) == 2


@pytest.mark.parametrize("answer, name, kind", [("oil", "SLICK", "oil_hydrocarbon"), ("algae", "ALGAE", "algal_bloom"),
                                                ("muddy_water", "MUD", "river_sediment")])
def test_each_type_has_its_incidents(db, answer, name, kind):
    (patch,) = read(db, "P", "photo", seen("unknown" and "algae"))
    incident = say(db, patch, answer)["incident"]
    assert incident["incident_id"] == f"{name}-20261228-{patch}" and incident["pollution_type"] == kind
    assert db.candidate(patch)["state"] == answer
    assert db.stats()[f"candidates_{answer}"] == 1 and db.stats()["incidents_by_type"] == {kind: 1}


def test_a_corrected_type_moves_the_find(db):
    a, b = found(db, "A", slick(90, area_km2=16.0), slick(80, area_km2=28.0))
    slicks = say(db, a)["incident"]["incident_id"]
    say(db, b, incident=slicks)
    bloom = say(db, a, "algae")["incident"]["incident_id"]
    assert everything(db) == {slicks: ("confirmed", 28.0), bloom: ("confirmed", 16.0)}
    assert "another type" in refused(409, db, b, "algae", incident=slicks)
    assert "another type" in refused(409, db, b, "oil", incident=bloom)
    say(db, a)
    assert everything(db) == {slicks: ("confirmed", 44.0), bloom: ("withdrawn", 16.0)}


def test_radar_photo_and_map_of_one_thing_are_one_incident(db):
    """Expected: one incident, and no area counts twice."""
    one, two = found(db, "A", slick(90, area_km2=10.0), replace(slick(80, area_km2=6.0), outline=ELSEWHERE))
    (photo,) = read(db, "P", "photo", seen("oil", area_km2=12.0), captured=NOW - 8 * HOUR)
    (daily,) = read(db, "M", "map", seen("algae", area_km2=90.0), captured=NOW - 8 * HOUR)
    name = say(db, one)["incident"]["incident_id"]
    assert say(db, photo)["incident"]["incident_id"] == name and everything(db) == {name: ("confirmed", 12.0)}
    joined = say(db, two, incident=name)["incident"]
    assert joined["size_km2"] == 16.0 and joined["image_id"] == "A"       # both pieces of radar are more than the photo
    assert say(db, daily)["incident"]["incident_id"] == name
    assert db.incident_by_id(name)["size_km2"] == 90.0
    say(db, daily, "not_oil")
    say(db, two, "not_oil")
    assert everything(db) == {name: ("confirmed", 12.0)}


def test_a_photo_over_two_pieces_makes_them_one_incident_in_every_order(db):
    """Expected: the photo shows one film where radar showed two pieces, so there is one incident of 20 km2."""
    wide = {"type": "MultiPolygon", "coordinates": [[[[50.9, 41.9], [52.2, 41.9], [52.2, 43.2], [50.9, 43.2], [50.9, 41.9]]]]}
    one, two = found(db, "A", slick(90, area_km2=10.0), replace(slick(80, area_km2=8.0), outline=ELSEWHERE))
    (photo,) = read(db, "P", "photo", seen("oil", outline=wide, area_km2=20.0), captured=NOW - 8 * HOUR)
    first, second = (say(db, patch)["incident"]["incident_id"] for patch in (one, two))
    assert first != second
    assert say(db, photo)["incident"]["incident_id"] == first
    assert everything(db) == {first: ("confirmed", 20.0), second: ("withdrawn", 8.0)}
    assert {db.candidate(patch)["incident_id"] for patch in (one, two, photo)} == {first}
    say(db, photo, "not_oil")
    assert everything(db)[first] == ("confirmed", 18.0)          # both were seen on the same pass
    say(db, two, "not_oil")
    assert say(db, two)["incident"]["incident_id"] == first and [row["answer"] for row in db.reviews_of(two)] == ["oil", "not_oil", "oil"]


def test_the_same_oil_on_two_passes_of_a_satellite_is_not_added_up(db):
    """Expected: the third find is a new sighting. It gets its own incident, as when a person names the first one."""
    (morning,) = found(db, "A", slick(area_km2=10.0), captured=NOW - 20 * HOUR)
    (photo,) = read(db, "P", "photo", seen("oil", area_km2=9.0), captured=NOW - 15 * HOUR)
    (evening,) = found(db, "B", slick(area_km2=11.0), captured=NOW - 8 * HOUR)
    name = say(db, morning)["incident"]["incident_id"]
    assert say(db, photo)["incident"]["incident_id"] == name
    other = say(db, evening)["incident"]["incident_id"]
    assert other != name and everything(db) == {name: ("confirmed", 10.0), other: ("confirmed", 11.0)}
    assert "same pass" in refused(409, db, evening, incident=name)


def test_a_leak_that_lasts_is_one_incident_a_day(db):
    """Expected: no chain over days. Yesterday's sighting is still active, and nothing is added up."""
    today = datetime.now(timezone.utc)
    names = []
    for day in (4, 3, 2, 1):
        (radar,) = found(db, f"R{day}", slick(area_km2=10.0), captured=today - day * DAY)
        (photo,) = read(db, f"P{day}", "photo", seen("oil", area_km2=9.0), captured=today - day * DAY + 5 * HOUR)
        names.append(say(db, radar)["incident"]["incident_id"])
        assert say(db, photo)["incident"]["incident_id"] == names[-1]
    assert len(set(names)) == 4 and set(everything(db).values()) == {("confirmed", 10.0)}
    assert [db.incident_by_id(name)["status"] for name in names] == ["past", "past", "active", "active"]


def test_pieces_of_two_passes_that_were_joined_are_not_added_up(db):
    one, two = (found(db, name, slick(area_km2=area), captured=when)[0]
                for name, area, when in (("A", 10.0, NOW - 20 * HOUR), ("B", 11.0, NOW - 8 * HOUR)))
    name = say(db, one)["incident"]["incident_id"]
    db.add_review(two, "reviewer-1", "oil", None, name, NOW)
    assert say(db, two)["incident"]["size_km2"] == 11.0


def test_other_places_and_other_days_stay_apart(db):
    (radar,) = found(db, "A", slick())
    (away,) = read(db, "P1", "photo", seen("oil", outline=ELSEWHERE))
    (before,) = read(db, "P2", "photo", seen("oil"), captured=NOW - 30 * HOUR)
    name = say(db, radar)["incident"]["incident_id"]
    assert say(db, away)["incident"]["incident_id"] != name and say(db, before)["incident"]["incident_id"] != name
    assert "24 hours" in refused(409, db, before, incident=name)
    assert say(db, away, incident=name)["incident"]["incident_id"] == name      # a person may know better
    own = f"SLICK-20261228-{radar}"
    assert say(db, radar, incident=own)["incident"]["incident_id"] == own == name


def test_the_type_can_be_named_again(db):
    (patch,) = found(db, "A", slick())
    read(db, "P", "photo", captured=NOW - 20 * HOUR)
    read(db, "M", "map", captured=NOW - 8 * HOUR)
    read(db, "OLD", "map", captured=NOW - 40 * HOUR)
    (find,) = db.finds_around(NOW - 3 * HOUR, DAY)
    assert find["patch_id"] == patch and find["outline"] == OUTLINE
    assert [view["image_id"] for view in db.views_around(find["captured_at"], DAY)] == ["M", "P"]
    db.name_type(patch, Kind("algae", "high", ["One.", "Two."]))
    now = db.candidate(patch)
    assert (now["likely_type"], now["type_confidence"], now["type_reasons"]) == ("algae", "high", ["One.", "Two."])
    with pytest.raises(psycopg.errors.CheckViolation):
        db.name_type(patch, Kind("unknown", "high"))


OLD = """
INSERT INTO images (image_id, platform, captured_at, capture_ended_at, footprint, sea_area_km2, status, file_key, file_sha256,
    stored_at, valid_share) VALUES ('A', 'sentinel-1a', now(), now(), '{}', 1, 'stored', 'k', 'c', now(), 1);
INSERT INTO image_checks (image_id, state, result, detector, checked_at) VALUES ('A', 'done', 'possible_slicks', 'x', now());
INSERT INTO patches (image_id, outline, centre_lat, centre_lon, area_km2, length_km, contrast_db, wind_ms, score)
    SELECT 'A', '{"type": "MultiPolygon", "coordinates": [[[[51, 42], [51.1, 42], [51.1, 42.1], [51, 42]]]]}', 42, 51, 4.5, 9, 3, 4, n
    FROM generate_series(1, 4) n;
INSERT INTO patch_pictures SELECT patch_id, 'png' FROM patches;
INSERT INTO incidents (incident_id, status, image_id, confirmed_by, confirmed_at, detected_at, pollution_type, size_km2)
    VALUES ('SLICK-20261228-1', 'confirmed', 'A', 'reviewer-1', now(), now(), 'oil_hydrocarbon', 4.5);
INSERT INTO reviews (patch_id, reviewer, answer, incident_id, reviewed_at) VALUES
    (1, 'reviewer-1', 'oil', 'SLICK-20261228-1', now()), (2, 'reviewer-1', 'not_oil', NULL, now()), (3, 'r', 'unsure', NULL, now());
UPDATE worker_status SET last_loop_at = '2026-12-28 12:00+00';
"""


@pytest.mark.parametrize("version", [3, 4])
def test_a_database_of_an_earlier_version_keeps_everything(database_url, monkeypatch, tmp_path, version):
    for file in sorted(db_module.MIGRATIONS.glob("*.sql"))[:version]:
        shutil.copy(file, tmp_path)
    db = Database(database_url)
    with monkeypatch.context() as old:
        old.setattr(db_module, "MIGRATIONS", tmp_path)
        assert len(db.migrate()) == version
    db._run(OLD)
    tables = ("incidents", "reviews", "patches", "patch_pictures", "images", "image_checks", "worker_status")
    before = {table: db._all(f"SELECT * FROM {table} ORDER BY 1") for table in tables}
    assert db.migrate()[-1] == "005_types.sql"
    for table, rows in before.items():
        after = db._all(f"SELECT * FROM {table} ORDER BY 1")
        assert [{key: row[key] for key in old_row} for row, old_row in zip(after, rows)] == rows and len(after) == len(rows)
    finds = {find["patch_id"]: find for find in db.candidates("all")}
    assert {number: find["state"] for number, find in finds.items()} == {1: "oil", 2: "not_oil", 3: "unsure", 4: "waiting"}
    assert {(find["source"], find["likely_type"], find["type_confidence"]) for find in finds.values()} == {("radar", "oil", "low")}
    assert finds[1]["type_reasons"] == slick_reason()
    db.recover_stuck(NOW)
    assert db.count_checks() == {"done": 1}
    review(db, 1, "reviewer-2", "algae", None, None, NOW)           # an old answer can be corrected to a new type
    assert db.incident_by_id("SLICK-20261228-1")["status"] == "withdrawn"
    db.close()


def slick_reason():
    from src.detection.kind import likely_type
    return likely_type("radar").reasons
