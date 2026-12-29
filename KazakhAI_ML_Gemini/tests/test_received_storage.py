"""Images from other satellites in the database, beside those of Sentinel-1."""
import threading
from datetime import datetime, timedelta, timezone

import pytest

from src.images.files import SavedFile
from src.images.received import received_id
from src.storage.db import Database
from test_checks_storage import HOUR, MINUTE, NOW, outcome, slick
from test_review import refused, say
from test_reviews_storage import confirm, found, numbers
from tests_support import store_image

FOOTPRINT = {"type": "Polygon", "coordinates": [[[50, 42], [51, 42], [51, 43], [50, 42]]]}
FILE = SavedFile("radar/2026/12/K.tif", "cd" * 32, 11_000_000)

def received(name="K", platform="kazsar-1", captured=NOW - 3 * HOUR, noise_db=None):
    return {"image_id": name, "platform": platform, "captured_at": captured, "footprint": FOOTPRINT,
            "sea_area_km2": 10_557.5, "valid_share": 0.998, "noise_db": noise_db, "sea_db": -14.2,
            "original_sha256": "ef" * 32}

def test_a_received_image_waits_for_its_check(db):
    assert db.add_received(received(noise_db=-22.5), FILE, NOW) is True
    image = db.image("K")
    known = {**received(noise_db=-22.5), "status": "stored", "capture_ended_at": NOW - 3 * HOUR, "published_at": NOW,
             "stored_at": NOW, "file_key": FILE.key, "file_sha256": FILE.sha256, "file_bytes": FILE.bytes, "units_spent": 0,
             "check_state": "waiting", "orbit_direction": None, "relative_orbit": None}
    assert {key: image[key] for key in known} == known
    assert db.image_waiting(NOW) is False and db.units_this_month(NOW) == 0      # there is nothing to download
    claimed = db.claim_check(NOW)
    assert claimed["image_id"] == "K" and claimed["noise_db"] == -22.5 and claimed["platform"] == "kazsar-1"

def test_the_same_image_is_kept_once(db, database_url):
    databases, answers, start = [Database(database_url) for _ in range(4)], [], threading.Barrier(4)
    def run(one):
        start.wait()
        answers.append(one.add_received(received(), FILE, NOW))
    threads = [threading.Thread(target=run, args=(one,)) for one in databases]
    for t in threads: t.start()
    for t in threads: t.join()
    for one in databases: one.close()
    assert sorted(answers) == [False, False, False, True]
    assert db.count_images() == {"stored": 1} and db.count_checks() == {"waiting": 1}

def test_the_id_names_the_satellite_the_time_and_the_call():
    told = {"captured_at": datetime(2026, 9, 4, 22, 2, 28, 175000, tzinfo=timezone.utc), "values": "amplitude", "factor": 1e-6,
            "band": 1, "noise_db": None, "polarisation": "VV"}
    name = received_id("iceye-x49", "ab" * 32, told)
    assert name.startswith("iceye-x49_20260904T220228_") and len(name) == len("iceye-x49_20260904T220228_") + 12
    assert name == received_id("iceye-x49", "ab" * 32, dict(reversed(told.items())))
    elsewhere = told["captured_at"].astimezone(timezone(timedelta(hours=4)))
    assert name == received_id("iceye-x49", "ab" * 32, {**told, "captured_at": elsewhere})
    changes = [{"captured_at": told["captured_at"] + timedelta(milliseconds=1)}, {"values": "power"}, {"factor": 2e-6},
               {"band": 2}, {"noise_db": -22.0}, {"polarisation": "HH"}]
    others = {received_id("iceye-x49", "ab" * 32, {**told, **change}) for change in changes}
    others |= {received_id("iceye-x49", "ac" * 32, told), received_id("iceye-x50", "ab" * 32, told)}
    assert len(others) == 8 and name not in others

def test_satellites_are_counted_apart(db):
    assert db.satellites() == []
    first, second, third, _ = found(db, "A", slick(90), slick(80), slick(70), slick(60))
    store_image(db, "B", NOW - HOUR, NOW)
    confirm(db, first)
    say(db, second, "not_oil")
    say(db, third, "unsure")
    say(db, third, "not_oil")
    db.add_received(received(captured=NOW - 30 * HOUR), FILE, NOW)
    assert db.satellites() == [
        {"platform": "kazsar-1", "images": 1, "images_checked": 0, "last_image_at": NOW - 30 * HOUR,
         "finds": {"waiting": 0, "oil": 0, "algae": 0, "muddy_water": 0, "not_oil": 0, "unsure": 0}},
        {"platform": "sentinel-1a", "images": 2, "images_checked": 1, "last_image_at": NOW - HOUR,
         "finds": {"waiting": 1, "oil": 1, "algae": 0, "muddy_water": 0, "not_oil": 2, "unsure": 0}}]

def test_what_two_satellites_see_counts_once(db):
    """They can pass within minutes of each other."""
    (ours,) = found(db, "A", slick())
    db.add_received(received(captured=NOW - 3 * HOUR + MINUTE), FILE, NOW)
    db.check_done(db.claim_check(NOW), outcome(slick()), NOW)
    (theirs,) = numbers(db.patches_of("K"))
    assert numbers(db.candidates_of_pass(NOW - 3 * HOUR, "sentinel-1a")) == [ours]
    assert numbers(db.candidates_of_pass(NOW - 3 * HOUR, "kazsar-1")) == [theirs]
    name = say(db, ours)["incident"]["incident_id"]
    joined = say(db, theirs)["incident"]        # at the same place a minute later: the same slick, so it counts once
    assert joined["incident_id"] == name and joined["size_km2"] == slick().area_km2

def test_the_worker_says_whether_sentinel_1_is_on(db):
    db.worker_alive(NOW, sentinel_1=False)
    assert (db.worker_status()["sentinel_1"], db.worker_status()["last_loop_at"]) == (False, NOW)
    db.worker_alive(NOW)
    assert db.worker_status()["sentinel_1"] is True
