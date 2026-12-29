import logging
import os
import signal
import subprocess
import sys
import textwrap
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest

import src.worker as worker_module
from src.detection.check import CheckError, CheckResult, check_image
from src.detection.conditions import WeatherNotReady
from src.images.catalogue import CatalogueError, CatalogueImage, Found
from src.images.files import FileError, SavedFile
from src.images.radar import FetchResult, LoginError, RadarError, ServiceError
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
        self.refreshes = self.unreadable = 0
        self.radar_problem_with, self.content = None, b"pixels of "
        self.checked, self.check_problem = [], None
        self.forecasts, self.forecast_problem, self.newer_wind = [], None, True

    def worker(self):
        return Worker(self.db, clock=lambda: self.now, find=self.find, fetch=self.fetch,
                      check_files=self.check_files, refresh=self.refresh, check=self.check, forecast=self.forecast)

    def find(self, start, end):
        self.windows.append((start, end))
        if self.catalogue_problem:
            raise self.catalogue_problem
        return Found(list(self.catalogue), self.unreadable)

    def fetch(self, image, target):
        self.fetched.append(image["image_id"])
        if self.radar_problem and self.radar_problem_with in (None, image["image_id"]):
            raise self.radar_problem
        target.write_bytes(self.content + image["image_id"].encode())
        return FetchResult(units_spent=42.5, valid_share=0.98)

    def check_files(self):
        if self.files_problem:
            raise self.files_problem

    def check(self, image):
        self.checked.append(image["image_id"])
        if self.check_problem:
            raise self.check_problem
        return CheckResult(result="nothing_found", checkable_share=0.9, left_out={"ice": 0.1}, wind_low_ms=3,
                           wind_high_ms=7, weather_source="a weather model", detector="test-1")

    def forecast(self, db, incident, now):
        name = incident["incident_id"]
        self.forecasts.append(name)
        if self.forecast_problem and name.startswith(self.forecast_problem[0]):
            raise self.forecast_problem[1]
        if self.newer_wind:
            db.save_forecast(name, {"made_at": now, "starts_at": now, "pieces": [], "wind_run": now - 6 * HOUR, "settings": {}})
        return self.newer_wind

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
    monkeypatch.setenv("PHOTOS", "off")     # they have their own tests, in test_worker_photos.py
    monkeypatch.setenv("MAPS", "off")
    monkeypatch.setenv("IMAGE_DIR", str(tmp_path / "images"))
    return World(db)

def test_new_image_ends_up_stored(world, db, tmp_path):
    world.catalogue = [picture(1)]
    work(world.worker())
    row = db.image(picture(1).image_id)
    assert row["status"] == "stored" and row["attempts"] == 1 and row["last_error"] is None
    assert row["file_key"] == f"radar/2026/12/{picture(1).image_id}-{row['file_sha256'][:12]}.tif"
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
    world.catalogue, world.radar_problem = [picture(1)], RadarError("Copernicus answered HTTP 400", units_spent=2.0)
    worker, name = world.worker(), picture(1).image_id
    for attempt, delay in enumerate((10 * MINUTE, HOUR, 6 * HOUR, 24 * HOUR), start=1):
        work(worker)
        row = db.image(name)
        assert (row["status"], row["attempts"], row["last_error"]) == (
            "waiting", attempt, "Copernicus answered HTTP 400")
        assert row["next_try_at"] == world.now + delay
        world.now += delay - MINUTE
        work(worker)
        assert len(world.fetched) == attempt     # not yet
        world.now += MINUTE
    work(worker)
    row = db.image(name)
    assert (row["status"], row["attempts"], row["last_error"]) == ("failed", 5, "Copernicus answered HTTP 400")
    assert row["units_spent"] == 10.0
    assert db.worker_status()["last_error"] == f"{name} was given up: Copernicus answered HTTP 400"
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

@pytest.mark.parametrize("problem", ["Copernicus answered HTTP 403: Insufficient processing units",
                                     "Copernicus answered HTTP 503: no reason given"])
def test_no_image_is_given_up_while_copernicus_is_away(world, db, problem):
    world.catalogue = [picture(n) for n in (1, 2, 3)]
    world.radar_problem = ServiceError(problem, units_spent=1.0)
    worker = world.worker()
    for _ in range(4 * 24 * 2):                  # two days, looking every quarter of an hour
        work(worker)
        world.now += 15 * MINUTE
    assert len(world.fetched) <= 4 * 24 * 2      # and Copernicus is not flooded with requests
    assert db.count_images() == {"waiting": 3}
    assert db.worker_status()["last_error"] == problem
    world.radar_problem = None
    for _ in range(3):
        work(worker)
        world.now += 15 * MINUTE
    assert db.count_images() == {"stored": 3}

def test_image_that_copernicus_cannot_make_does_not_block_the_others(world, db):
    bad = picture(1).image_id
    world.catalogue = [picture(n) for n in (1, 2, 3)]
    world.radar_problem, world.radar_problem_with = ServiceError("Copernicus answered HTTP 500"), bad
    worker = world.worker()
    for _ in range(4):
        work(worker)
        world.now += 15 * MINUTE
    assert db.count_images() == {"stored": 2, "waiting": 1}
    for _ in range(40):                          # it has its five tries, then it is given up
        work(worker)
        world.now += HOUR
    row = db.image(bad)
    assert (row["status"], row["attempts"], row["last_error"]) == ("failed", 5, "Copernicus answered HTTP 500")

def test_entries_that_cannot_be_read_are_reported(world, db):
    world.catalogue, world.unreadable = [picture(1)], 2
    work(world.worker())
    assert db.image(picture(1).image_id)["status"] == "stored"
    assert db.worker_status()["last_error"] == "2 catalogue entries could not be read. The log has their names."

def test_database_that_restarts_at_the_last_moment_costs_nothing(world, db, monkeypatch):
    world.catalogue, calls, waits = [picture(1)], [], []
    keep = db.image_stored
    def flaky(*arguments):
        calls.append(arguments)
        if len(calls) < 3:
            raise psycopg.OperationalError("the connection is lost")
        keep(*arguments)
    monkeypatch.setattr(db, "image_stored", flaky)
    monkeypatch.setattr(worker_module.time, "sleep", waits.append)
    work(world.worker())
    row = db.image(picture(1).image_id)
    assert (row["status"], row["units_spent"]) == ("stored", 42.5)
    assert len(world.fetched) == 1 and len(waits) == 2

def test_other_pixels_after_a_lost_update_do_not_block_the_image(world, db, monkeypatch, tmp_path):
    world.catalogue = [picture(1)]
    keep = db.image_stored
    monkeypatch.setattr(worker_module.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(db, "image_stored", lambda *a: (_ for _ in ()).throw(psycopg.OperationalError("lost")))
    worker = world.worker()
    with pytest.raises(psycopg.OperationalError):
        worker.tick()                            # the file is there, the row does not know it
    monkeypatch.setattr(db, "image_stored", keep)
    world.now += 2 * HOUR
    world.content = b"slightly different pixels of "
    work(worker)
    row = db.image(picture(1).image_id)
    assert row["status"] == "stored"
    assert (tmp_path / "images" / row["file_key"]).read_bytes().startswith(world.content)

def test_unexpected_trouble_in_a_round_is_reported(world, db, monkeypatch):
    class Enough(BaseException):
        pass
    def rest(seconds):
        raise Enough
    monkeypatch.setattr(worker_module.time, "sleep", rest)
    world.files_problem = ZeroDivisionError("secret detail")
    db.add_images([picture(1)])
    with pytest.raises(Enough):
        world.worker().run()
    assert db.worker_status()["last_error"] == "The last round failed: ZeroDivisionError"

def test_same_problem_is_logged_once(world, caplog):
    world.catalogue, world.files_problem = [picture(1)], FileError("no bucket")
    worker = world.worker()
    for _ in range(5):
        work(worker)
        world.now += HOUR
    assert sum("no bucket" in r.getMessage() for r in caplog.records) == 1

def test_stored_image_is_checked_in_the_same_round(world, db):
    world.catalogue = [picture(1)]
    world.worker().tick()
    assert db.image(picture(1).image_id)["status"] == "stored" and world.checked == [picture(1).image_id]
    assert db.count_checks() == {"done": 1}

def test_one_check_in_each_round(world):
    world.catalogue = [picture(1), picture(2)]
    worker = world.worker()
    worker.tick()
    assert (len(world.fetched), len(world.checked)) == (1, 1)
    worker.tick()
    assert (len(world.fetched), len(world.checked)) == (2, 2)
    assert worker.tick() is False and len(world.checked) == 2

def test_failing_check_never_stops_downloads(world, db):
    world.catalogue, world.check_problem = [picture(n) for n in (1, 2, 3)], CheckError("The stored file has changed")
    worker = world.worker()
    work(worker)
    assert len(world.fetched) == 3 and db.count_images() == {"stored": 3} and len(world.checked) == 3
    for wait, tried in ((9 * MINUTE, 3), (MINUTE, 6), (HOUR, 9), (99 * HOUR, 9)):     # three attempts for each
        world.now += wait
        work(worker)
        assert len(world.checked) == tried
    assert db.count_checks() == {"failed": 3}
    assert "could not be checked: The stored file has changed" in db.worker_status()["last_error"]

def test_unexpected_error_in_a_check_leaks_nothing(world, db):
    world.catalogue, world.check_problem = [picture(1)], ValueError("secret detail")
    work(world.worker())
    assert db._one("SELECT last_error FROM image_checks")["last_error"] == "Unexpected error: ValueError"

def test_check_waits_for_late_weather(world, db):
    world.catalogue, world.check_problem = [picture(1), picture(2)], WeatherNotReady("The weather is not there yet")
    worker = world.worker()
    work(worker)
    assert db.count_checks() == {"waiting": 2} and len(world.checked) == 2
    assert db.worker_status()["last_error"] is None        # nothing is wrong yet
    for _ in range(5):
        world.now += HOUR
        work(worker)
    world.check_problem = None
    world.now += HOUR
    work(worker)
    assert db.count_checks() == {"done": 2}

def test_check_without_weather_for_two_days_is_given_up(world, db):
    world.catalogue, world.check_problem = [picture(1)], WeatherNotReady("The weather is not there yet")
    worker = world.worker()
    work(worker)
    world.now += 49 * HOUR
    work(worker)
    assert db.count_checks() == {"failed": 1}
    assert "could not be checked: The weather is not there yet" in db.worker_status()["last_error"]

def test_checks_go_on_while_copernicus_is_away(world, db):
    db.add_images([picture(1)])
    db.image_stored(db.claim_image(START), SavedFile("k", "s", 1), FetchResult(units_spent=1, valid_share=1), START)
    world.catalogue, world.radar_problem = [picture(2)], ServiceError("Copernicus answered HTTP 503")
    work(world.worker())
    assert world.checked == [picture(1).image_id] and db.count_checks() == {"done": 1}

def test_bucket_that_is_away_uses_up_no_check(world, db):
    world.catalogue = [picture(1)]
    db.add_images(world.catalogue)
    db.image_stored(db.claim_image(START), SavedFile("k", "s", 1), FetchResult(units_spent=1, valid_share=1), START)
    world.files_problem = FileError("The storage bucket did not accept the request: 503")
    worker = world.worker()
    for _ in range(20):
        assert worker.tick() is False
        world.now += MINUTE
    assert world.checked == [] and db.count_checks() == {"waiting": 1}
    assert db.worker_status()["last_error"] == "The storage bucket did not accept the request: 503"
    world.files_problem = None
    work(worker)
    assert db.count_checks() == {"done": 1}

def test_stopped_check_is_picked_up_again(world, db):
    world.catalogue, world.check_problem = [picture(1)], worker_module.Stopped()
    with pytest.raises(worker_module.Stopped):
        world.worker().tick()
    assert db.count_checks() == {"waiting": 1}
    assert db._one("SELECT attempts FROM image_checks")["attempts"] == 0

def test_normal_worker_uses_the_real_check(db):
    assert Worker(db)._check is check_image

def test_past_period_is_also_checked(world, db):
    old = datetime(2025, 8, 16, 2, tzinfo=timezone.utc)
    world.catalogue = [picture(1, old), picture(2, old)]
    db.add_images([picture(5)])
    db.image_stored(db.claim_image(START), SavedFile("k", "s", 1), FetchResult(units_spent=1, valid_share=1), START)
    world.worker().run_period(old, old + 24 * HOUR)
    assert sorted(world.checked) == [picture(1).image_id, picture(2).image_id]     # not the one of today
    assert db.count_checks((old, old + 24 * HOUR)) == {"done": 2}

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

def test_past_period_also_takes_downloads_that_died(world, db):
    world.catalogue = [picture(1)]
    db.add_images(world.catalogue)
    db.claim_image(START - 5 * HOUR)
    assert world.worker().run_period(START - 24 * HOUR, START) == {"stored": 1}

@pytest.mark.parametrize("counts,problem,expected", [
    ({"stored": 3}, None, None),
    ({"stored": 2, "waiting": 1}, "Copernicus answered HTTP 503", "Copernicus answered HTTP 503\nThe images that "
     "are still waiting are fetched by the running worker, or by the same command later."),
    ({"stored": 2, "fetching": 1}, None, "The running worker is still fetching some of these images."),
    ({"stored": 2, "failed": 1}, None, "Some images were given up. The reasons are in /api/v1/images?status=failed.")])
def test_command_says_what_is_missing(counts, problem, expected):
    assert worker_module.what_is_missing(counts, problem) == expected

@pytest.mark.parametrize("checks,expected", [
    ({"done": 3}, None),
    ({"done": 2, "waiting": 1}, "Some images could not be checked yet. The running worker or the same command does "
     "it later."),
    ({"done": 2, "checking": 1}, "The running worker is still checking some of these images."),
    ({"done": 2, "failed": 1}, "Some images could not be checked. The reasons are in /api/v1/images.")])
def test_command_says_which_checks_are_missing(checks, expected):
    assert worker_module.what_is_missing({"stored": 3}, None, checks) == expected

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
        w.find_images = lambda start, end: w.Found([], 0)
        w.refresh_everything = lambda db: None
        def endless(image, target):
            target.write_bytes(b"half")
            print(target, flush=True)
            time.sleep(600)
        w.fetch_image = endless
        w.main([])
    """)
    root = Path(__file__).resolve().parent.parent
    process = subprocess.Popen([sys.executable, "-c", program], cwd=root, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True,
                               env={**os.environ, "DATABASE_URL": database_url, "IMAGE_DIR": str(tmp_path)})
    half = Path(process.stdout.readline().strip())
    assert half.exists() and db.image(picture(1).image_id)["status"] == "fetching"
    began = time.monotonic()
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=5) == 0 and time.monotonic() - began < 5
    row = db.image(picture(1).image_id)
    assert (row["status"], row["attempts"]) == ("waiting", 0)   # not the image's fault
    assert not half.exists()
    lines = process.stderr.read().splitlines()
    assert lines and all(line[:2] == "20" for line in lines)     # every line starts with the date

# ------------------------------------------------------------------ Sentinel-1 on or off
def received(db, name="K", captured=START - 5 * HOUR):
    assert db.add_received(
        {"image_id": name, "platform": "kazsar-1", "captured_at": captured, "footprint": {}, "sea_area_km2": 900.0,
         "valid_share": 1.0, "noise_db": None, "sea_db": -14.2, "original_sha256": "ef" * 32}, SavedFile(f"radar/{name}.tif", "cd" * 32, 9), START)

@pytest.mark.parametrize("text", ["off", " OFF "])
def test_without_sentinel_1_only_received_images_are_checked(world, db, monkeypatch, text):
    monkeypatch.setenv("SENTINEL_1", text)
    monkeypatch.delenv("CDSE_CLIENT_ID", raising=False)
    db.add_images([picture(1)])                 # found before it was switched off
    received(db)
    world.catalogue, world.radar_problem = [picture(2)], LoginError("There is no Copernicus login.")
    work(worker := world.worker())
    assert world.windows == [] and world.fetched == [] and world.checked == ["K"] and world.refreshes == 1
    status = db.worker_status()
    assert (status["sentinel_1"], status["last_error"], status["last_loop_at"]) == (False, None, START)
    assert db.count_images() == {"stored": 1, "waiting": 1} and worker.problem is None

@pytest.mark.parametrize("text,problem", [(None, None), ("on", None), ("On", None), ("", None),
                                          ("no", "SENTINEL_1 must be on or off. Until then it counts as on.")])
def test_everything_but_off_counts_as_on(world, db, monkeypatch, text, problem):
    monkeypatch.delenv("SENTINEL_1", raising=False)
    if text is not None:
        monkeypatch.setenv("SENTINEL_1", text)
    world.catalogue = [picture(1)]
    received(db)
    work(world.worker())
    assert world.fetched == [picture(1).image_id] and set(world.checked) == {"K", picture(1).image_id}
    assert (db.worker_status()["sentinel_1"], db.worker_status()["last_error"]) == (True, problem)

def test_received_images_are_checked_while_copernicus_is_away(world, db):
    world.catalogue, world.radar_problem = [picture(1)], LoginError("There is no Copernicus login.")
    received(db)
    work(world.worker())
    assert world.checked == ["K"]

def test_past_period_without_sentinel_1(world, db, database_url, monkeypatch, capsys):
    monkeypatch.setenv("SENTINEL_1", "off")
    monkeypatch.setenv("DATABASE_URL", database_url)
    received(db)
    for name in ("find_images", "fetch_image"):
        monkeypatch.setattr(worker_module, name, lambda *a: pytest.fail("asked Copernicus"))
    monkeypatch.setattr(worker_module, "check_image", world.check)
    monkeypatch.setattr(worker_module.files, "check", lambda: None)
    monkeypatch.setattr(worker_module.signal, "signal", lambda *a: None)
    with pytest.raises(SystemExit) as end:
        main(["--from", "2026-12-28", "--to", "2026-12-29"])
    assert end.value.code is None and world.checked == ["K"]
    assert capsys.readouterr().out.splitlines() == [
        "Sentinel-1 is switched off by SENTINEL_1, so no images were fetched.", "Images: 1 stored", "Checks: 1 done"]

def confirm(db, number, hours_ago=3):
    """A slick that somebody confirmed. Returns the name of its incident."""
    db.upsert_incident({"incident_id": f"SLICK-{number}", "status": "confirmed", "pollution_type": "oil_hydrocarbon", "size_km2": 5,
                        "image_id": picture(1).image_id, "confirmed_by": "reviewer-1", "confirmed_at": START,
                        "detected_at": START - hours_ago * HOUR})
    return f"SLICK-{number}"

@pytest.fixture
def seen(world, db):
    """One image is stored, so that there can be slicks."""
    world.catalogue = [picture(1)]
    work(world.worker())
    return world

def test_confirmed_slicks_get_their_forecast(seen, db):
    old, new = confirm(db, 1, hours_ago=100), confirm(db, 2)
    worker = seen.worker()
    assert worker.tick() and seen.forecasts == [new]
    work(worker)
    assert seen.forecasts == [new, old]
    seen.now += 4 * HOUR
    work(worker)
    assert seen.forecasts == [new, old]
    seen.now += 2 * HOUR                    # there may be a newer wind
    work(worker)
    assert seen.forecasts == [new, old, new]

def test_without_newer_wind_it_waits_half_an_hour(seen, db):
    name, worker = confirm(db, 1), seen.worker()
    work(worker)
    seen.now, seen.newer_wind = seen.now + 6 * HOUR, False
    for minutes, tries in ((0, 2), (29, 2), (1, 3)):
        seen.now += minutes * MINUTE
        work(worker)
        assert len(seen.forecasts) == tries
    db.forget_forecast(name)                # a new answer does not have to wait
    seen.newer_wind = True
    work(worker)
    assert len(seen.forecasts) == 4 and db.forecast_run(name)

@pytest.mark.parametrize("problem, reason", [
    (WeatherNotReady("NOAA's weather service answered HTTP 503"), "NOAA's weather service answered HTTP 503"),
    (ZeroDivisionError("secret detail"), "Unexpected error: ZeroDivisionError")])
def test_a_forecast_that_fails_stops_nothing_else(seen, db, problem, reason):
    bad, good = confirm(db, 1), confirm(db, 2, hours_ago=5)
    seen.catalogue.append(picture(2))
    seen.now += HOUR
    seen.forecast_problem = (bad, problem)
    worker = seen.worker()
    work(worker)
    assert seen.forecasts == [bad, good] and db.forecast_run(good) and db.forecast_run(bad) is None
    assert db.worker_status()["last_error"] == f"{bad} has no new forecast: {reason}"
    assert db.image(picture(2).image_id)["status"] == "stored" and len(seen.checked) == 2
    seen.now += 30 * MINUTE
    work(worker)
    assert seen.forecasts == [bad, good, bad]
