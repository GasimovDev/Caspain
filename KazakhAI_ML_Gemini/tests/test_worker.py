import logging
import os
import signal
import subprocess
import sys
import textwrap
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.images.catalogue import CatalogueError, CatalogueImage
from src.images.files import FileError, SavedFile
from src.images.radar import FetchResult, LoginError, RadarError
from src.storage.db import Database
from src.worker import MONTHLY_UNITS, Worker, main

START = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
MINUTE, HOUR = timedelta(minutes=1), timedelta(hours=1)

def picture(number, captured=START - 3 * HOUR):
    return CatalogueImage(
        image_id=f"S1D_IW_GRDH_1SDV_20261228T09000{number}_20261228T090025_006099_00BD11_C42F_COG",
        platform="sentinel-1d", captured_at=captured + number * MINUTE,
        capture_ended_at=captured + number * MINUTE + timedelta(seconds=25), published_at=START - HOUR,
        orbit_direction="descending", relative_orbit=108, sea_area_km2=9796.6,
        footprint={"type": "Polygon", "coordinates": [[[50, 42], [51, 42], [51, 43], [50, 43], [50, 42]]]})

class World:
    """A clock, a catalogue, a radar service and a file store that the test controls."""
    def __init__(self, db):
        self.db, self.now = db, START
        self.catalogue, self.windows, self.fetched = [], [], []
        self.radar_problem = self.catalogue_problem = self.files_problem = self.refresh_problem = None
        self.refreshes = 0

    def worker(self):
        return Worker(self.db, clock=lambda: self.now, find=self.find, fetch=self.fetch,
                      check_files=self.check_files, refresh=self.refresh)

    def find(self, start, end):
        self.windows.append((start, end))
        if self.catalogue_problem:
            raise self.catalogue_problem
        return list(self.catalogue)

    def fetch(self, image, target):
        self.fetched.append(image["image_id"])
        if self.radar_problem:
            raise self.radar_problem
        target.write_bytes(b"pixels of " + image["image_id"].encode())
        return FetchResult(units_spent=42.5, valid_share=0.98)

    def check_files(self):
        if self.files_problem:
            raise self.files_problem

    def refresh(self, db):
        self.refreshes += 1
        if self.refresh_problem:
            raise self.refresh_problem

def work(worker):
    """What the worker does until it has nothing left to do right now."""
    for _ in range(50):
        if not worker.tick():
            return
    pytest.fail("The worker never came to rest.")

@pytest.fixture
def world(db, tmp_path, monkeypatch):
    monkeypatch.delenv("BUCKET", raising=False)
    monkeypatch.setenv("IMAGE_DIR", str(tmp_path / "images"))
    return World(db)

def test_new_image_ends_up_stored(world, db, tmp_path):
    world.catalogue = [picture(1)]
    work(world.worker())
    row = db.image(picture(1).image_id)
    assert row["status"] == "stored" and row["attempts"] == 1 and row["last_error"] is None
    assert row["file_key"] == f"radar/2026/12/{picture(1).image_id}.tif"
    stored = tmp_path / "images" / row["file_key"]
    assert stored.read_bytes() == b"pixels of " + picture(1).image_id.encode()
    assert row["file_bytes"] == stored.stat().st_size and len(row["file_sha256"]) == 64
    assert row["stored_at"] == START and row["units_spent"] == 42.5 and row["valid_share"] == 0.98

def test_oldest_image_comes_first_and_each_only_once(world):
    world.catalogue = [picture(3), picture(1), picture(2)]
    worker = world.worker()
    work(worker)
    world.now += HOUR
    work(worker)
    assert world.fetched == [picture(n).image_id for n in (1, 2, 3)]

def test_failed_image_is_tried_again(world, db):
    world.catalogue, world.radar_problem = [picture(1)], RadarError("Copernicus answered HTTP 502", units_spent=2.0)
    worker, name = world.worker(), picture(1).image_id
    for attempt, delay in enumerate((10 * MINUTE, HOUR, 6 * HOUR, 24 * HOUR), start=1):
        work(worker)
        row = db.image(name)
        assert (row["status"], row["attempts"], row["last_error"]) == (
            "waiting", attempt, "Copernicus answered HTTP 502")
        assert row["next_try_at"] == world.now + delay
        world.now += delay - MINUTE
        work(worker)
        assert len(world.fetched) == attempt     # not yet
        world.now += MINUTE
    work(worker)
    row = db.image(name)
    assert (row["status"], row["attempts"], row["last_error"]) == ("failed", 5, "Copernicus answered HTTP 502")
    assert row["units_spent"] == 10.0
    world.now += 48 * HOUR
    work(worker)
    assert len(world.fetched) == 5

def test_success_after_a_failure_clears_the_reason(world, db):
    world.catalogue, world.radar_problem = [picture(1)], RadarError("busy", units_spent=2.0)
    worker = world.worker()
    work(worker)
    world.radar_problem = None
    world.now += 10 * MINUTE
    work(worker)
    row = db.image(picture(1).image_id)
    assert (row["status"], row["last_error"], row["units_spent"]) == ("stored", None, 44.5)

def test_unexpected_error_does_not_stop_the_worker_or_leak_details(world, db):
    world.catalogue, world.radar_problem = [picture(1), picture(2)], OSError("disk full near s3cret-word")
    work(world.worker())
    row = db.image(picture(1).image_id)
    assert row["status"] == "waiting" and row["last_error"] == "Unexpected error: OSError"
    assert len(world.fetched) == 2

def test_stopped_download_is_picked_up_again(world, db):
    db.add_images([picture(1)])
    assert db.claim_image(START - 61 * MINUTE)["attempts"] == 1   # by a worker that then lost power
    world.now = START - 2 * MINUTE
    worker = world.worker()
    work(worker)
    assert world.fetched == []                   # it may still be running
    world.now = START
    work(worker)
    assert db.image(picture(1).image_id)["status"] == "stored"

def test_image_that_kills_the_worker_is_given_up(world, db):
    db.add_images([picture(1)])
    for attempt in range(5):
        assert db.claim_image(START + attempt * 2 * HOUR)
        db.recover_stuck(START + attempt * 2 * HOUR + HOUR + MINUTE)
    row = db.image(picture(1).image_id)
    assert (row["status"], row["last_error"]) == ("failed", "The download was interrupted 5 times.")

def test_late_result_of_a_replaced_attempt_is_ignored(world, db):
    db.add_images([picture(1)])
    old = db.claim_image(START)
    db.recover_stuck(START + 2 * HOUR)
    new = db.claim_image(START + 2 * HOUR)
    db.image_failed(old, "too late", 3.0, START + 2 * HOUR)
    row = db.image(new["image_id"])
    assert (row["status"], row["attempts"], row["last_error"]) == ("fetching", 2, None)

def test_two_workers_never_take_the_same_image(db, database_url):
    db.add_images([picture(1), picture(2)])
    other = Database(database_url)
    with db.transaction():
        first = db.claim_image(START)            # not committed yet
        with other.transaction() as conn:
            conn.execute("SET LOCAL lock_timeout = '2s'")
            second = other.claim_image(START)
            assert other.claim_image(START) is None  # does not wait either
    other.close()
    assert {first["image_id"], second["image_id"]} == {picture(1).image_id, picture(2).image_id}

def test_catalogue_down_does_not_stop_downloads(world, db):
    db.add_images([picture(1)])
    world.catalogue_problem = CatalogueError("The Copernicus catalogue did not answer: HTTP 503")
    work(world.worker())
    assert db.image(picture(1).image_id)["status"] == "stored"
    status = db.worker_status()
    assert status["last_error"] == "The Copernicus catalogue did not answer: HTTP 503"
    assert status["last_error_at"] == START and status["last_search_at"] is None

def test_search_goes_back_over_the_time_that_was_missed(world):
    worker = world.worker()
    work(worker)
    world.catalogue_problem = CatalogueError("down")
    for _ in range(4):
        world.now += 12 * HOUR
        work(worker)
    world.catalogue_problem = None
    world.now += HOUR
    work(worker)
    assert world.windows[0] == (START - 48 * HOUR, START)
    assert world.windows[-1] == (START - 72 * HOUR, world.now)

def test_search_every_30_minutes_and_refresh_every_hour(world):
    worker = world.worker()
    for _ in range(121):
        work(worker)
        world.now += MINUTE
    assert len(world.windows) == 5 and world.refreshes == 3

def test_worker_reports_that_it_is_alive(world, db):
    worker = world.worker()
    work(worker)
    assert db.worker_status()["last_search_at"] == START
    world.now += 7 * MINUTE
    world.refresh_problem = RuntimeError("secret detail")
    work(worker)
    status = db.worker_status()
    assert status["last_loop_at"] == START + 7 * MINUTE and status["last_search_at"] == START
    assert status["last_error"] is None
    world.now += HOUR
    work(worker)
    assert db.worker_status()["last_error"] == "The weather and risk refresh failed: RuntimeError"

def test_quota_stops_downloads_and_says_so(world, db):
    db.add_images([picture(1), picture(2)])
    db.image_stored(db.claim_image(START), SavedFile("radar/A.tif", "0" * 64, 1), FetchResult(MONTHLY_UNITS, 1.0), START)
    work(world.worker())
    assert world.fetched == []
    row = db.image(picture(2).image_id)
    assert row["status"] == "waiting" and row["attempts"] == 0
    assert db.worker_status()["last_error"] == "Monthly Copernicus quota reached."
    world.now = datetime(2027, 1, 1, 0, 1, tzinfo=timezone.utc)
    work(world.worker())
    assert db.image(picture(2).image_id)["status"] == "stored"

@pytest.mark.parametrize("what,problem", [
    ("radar_problem", LoginError("Copernicus refused CDSE_CLIENT_ID and CDSE_CLIENT_SECRET.")),
    ("files_problem", FileError("The storage bucket did not accept the request: 403"))])
def test_wrong_settings_do_not_use_up_the_attempts(world, db, what, problem):
    world.catalogue = [picture(1), picture(2)]
    setattr(world, what, problem)
    worker = world.worker()
    for _ in range(100):                         # someone corrects the setting four days later
        work(worker)
        world.now += HOUR
    assert len(world.fetched) <= 100
    row = db.image(picture(1).image_id)
    assert row["status"] == "waiting" and row["attempts"] == 0
    assert db.worker_status()["last_error"] == str(problem)
    setattr(world, what, None)
    work(worker)
    assert db.image(picture(1).image_id)["status"] == db.image(picture(2).image_id)["status"] == "stored"

def test_same_problem_is_logged_once(world, caplog):
    world.catalogue, world.files_problem = [picture(1)], FileError("no bucket")
    worker = world.worker()
    for _ in range(5):
        work(worker)
        world.now += HOUR
    assert sum("no bucket" in r.getMessage() for r in caplog.records) == 1

def test_past_period_is_fetched_once(world, db):
    old = datetime(2025, 8, 16, 2, tzinfo=timezone.utc)
    world.catalogue = [picture(1, old), picture(2, old)]
    db.add_images([picture(5)])                  # belongs to the normal worker
    first = db.claim_image(START, period=(old, old + HOUR)) if db.add_images([picture(1, old)]) else None
    for attempt in range(1, 5):
        db.image_failed(first, "x", 0, START)
        with db.transaction() as conn:
            conn.execute("UPDATE images SET next_try_at = NULL")
        first = db.claim_image(START, period=(old, old + HOUR))
    db.image_failed(first, "x", 0, START)
    assert db.image(picture(1).image_id)["status"] == "failed"

    counts = world.worker().run_period(datetime(2025, 8, 16, tzinfo=timezone.utc), datetime(2025, 8, 18, tzinfo=timezone.utc))
    assert counts == {"stored": 2}               # a failed image gets a new chance
    assert world.windows == [(datetime(2025, 8, 16, tzinfo=timezone.utc), datetime(2025, 8, 18, tzinfo=timezone.utc))]
    assert db.image(picture(5).image_id)["status"] == "waiting"
    assert db.worker_status()["last_search_at"] is None and db.worker_status()["last_loop_at"] is None
    assert world.worker().run_period(datetime(2025, 8, 16, tzinfo=timezone.utc), datetime(2025, 8, 18, tzinfo=timezone.utc)) == {"stored": 2}
    assert len(world.fetched) == 2

@pytest.mark.parametrize("arguments", [["--from", "2025-08-16"], ["--from", "2025-08-18", "--to", "2025-08-16"],
                                       ["--from", "yesterday", "--to", "2025-08-16"]])
def test_unclear_period_is_refused(arguments):
    with pytest.raises(SystemExit) as stop:
        main(arguments)
    assert stop.value.code == 2

def test_stop_signal_ends_a_running_download_at_once(db, database_url, tmp_path):
    """Runs the real program with stand-ins, and stops it the way the hosting does."""
    db.add_images([picture(1)])
    program = textwrap.dedent("""
        import time
        import src.worker as w
        w.find_images = lambda start, end: []
        w.refresh_everything = lambda db: None
        def endless(image, target):
            target.write_bytes(b"half")
            print(target, flush=True)
            time.sleep(600)
        w.fetch_image = endless
        w.main([])
    """)
    root = Path(__file__).resolve().parent.parent
    process = subprocess.Popen([sys.executable, "-c", program], cwd=root, stdout=subprocess.PIPE, text=True,
                               env={**os.environ, "DATABASE_URL": database_url, "IMAGE_DIR": str(tmp_path)})
    half = Path(process.stdout.readline().strip())
    assert half.exists() and db.image(picture(1).image_id)["status"] == "fetching"
    began = time.monotonic()
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=5) == 0 and time.monotonic() - began < 5
    row = db.image(picture(1).image_id)
    assert (row["status"], row["attempts"]) == ("waiting", 0)   # not the image's fault
    assert not half.exists()
