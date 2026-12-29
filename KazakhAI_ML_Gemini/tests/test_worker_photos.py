"""How the worker fetches colour photos and daily maps next to the radar images. The sources are replaced."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

import src.worker as worker_module
from src.detection.check import CheckResult, PossibleSlick
from src.detection.day_map import DayRead
from src.images.catalogue import CatalogueImage
from src.images.files import FileError
from src.images.radar import RadarError, ServiceError
from src.images.sentinel2 import PhotoError
from src.worker import MONTHLY_UNITS, main
from tests.test_worker import HOUR, MINUTE, START, World, picture, work
from tests.tests_support import PNG, store_image

UTC = timezone.utc
SQUARE = {"type": "Polygon", "coordinates": [[[50, 40], [51, 40], [51, 41], [50, 41], [50, 40]]]}


def photo(number, captured=START - 5 * HOUR):
    return CatalogueImage(
        image_id=f"S2B_MSIL1C_2026122{number}T072619_N0512_R049_T39TVE_2026122{number}T092239", platform="sentinel-2b",
        captured_at=captured + number * MINUTE, capture_ended_at=captured + number * MINUTE, published_at=START - HOUR,
        orbit_direction="descending", relative_orbit=49, sea_area_km2=5000.0, footprint=SQUARE)


def find(kind):
    return PossibleSlick(outline=SQUARE, centre_lat=40.5, centre_lon=50.5, area_km2=30.0, length_km=9.0, contrast_db=None,
                         wind_ms=None, score=80, picture=PNG, likely_type=kind, type_confidence="medium", type_reasons=["Seen."])


def result(kind=None):
    return CheckResult(result="possible_slicks" if kind else "nothing_found", checkable_share=0.8, left_out={}, wind_low_ms=None,
                       wind_high_ms=None, weather_source=None, detector="test-1", patches=[find(kind)] if kind else [])


class Wide(World):
    """The world of the worker tests, with photos and maps."""

    def __init__(self, db):
        super().__init__(db)
        self.photos, self.photo_windows, self.read, self.named = [], [], [], []
        self.photo_problem = self.map_problem = self.list_problem = self.name_problem = None

    def worker(self):
        worker = super().worker()
        worker.list_photos, worker.name_finds = self.list_photos, self.name
        worker.readers = {name: reader for name, reader in (("map", self.read_map), ("photo", self.read_photo))
                          if name in worker.readers}
        return worker

    def list_photos(self, start, end):
        self.photo_windows.append((start, end))
        if self.list_problem:
            raise self.list_problem
        return self.photos

    def read_photo(self, image, folder, target):
        self.read.append(image["image_id"])
        if self.photo_problem:
            raise self.photo_problem
        target.write_bytes(b"kinds")
        return DayRead(result("oil"), image["captured_at"], 0.0)

    def read_map(self, image, folder, target):
        self.read.append(image["image_id"])
        if self.map_problem:
            raise self.map_problem
        target.write_bytes(b"values")
        return DayRead(result("algae"), image["captured_at"].replace(minute=12), 8.5)

    def name(self, db, moment):
        self.named.append(moment)
        if self.name_problem:
            raise self.name_problem


@pytest.fixture
def world(db, tmp_path, monkeypatch):
    for name in ("BUCKET", "PHOTOS", "MAPS", "SENTINEL_1"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("IMAGE_DIR", str(tmp_path / "images"))
    monkeypatch.setenv("CDSE_CLIENT_ID", "an id")
    monkeypatch.setenv("CDSE_CLIENT_SECRET", "a secret")
    monkeypatch.setattr(worker_module, "load", lambda name: type("Net", (), {"name": f"{name}-net-9"}) if name == "photo" else None)
    return Wide(db)


def finds(db):
    return {find["source"]: find["likely_type"] for find in db.candidates()}


def test_photos_and_maps_are_fetched_and_looked_through(world, db, tmp_path):
    world.catalogue, world.photos = [picture(1)], [photo(8)]
    work(world.worker())
    row = db.image(photo(8).image_id)
    assert (row["status"], row["source"], row["check_state"], row["units_spent"]) == ("stored", "photo", "done", 0)
    assert row["file_key"].startswith(f"photo/2026/12/{photo(8).image_id}-")
    assert (tmp_path / "images" / row["file_key"]).read_bytes() == b"kinds"
    today = db.image("S3-2026-12-28")
    assert (today["status"], today["source"], today["platform"], today["units_spent"]) == ("stored", "map", "sentinel-3", 8.5)
    assert today["captured_at"] == datetime(2026, 12, 28, 7, 12, tzinfo=UTC)        # the real time of the pass
    assert finds(db) == {"photo": "oil", "map": "algae"}
    assert db.count_images() == {"stored": 1} and db.worker_status()["last_error"] is None


def test_the_worker_says_what_it_looks_for(world, db):
    world.worker().tick()
    status = db.worker_status()
    assert (status["photos"], status["maps"], status["networks"]) == (True, True, {"photo": "photo-net-9"})


def test_photos_of_the_last_three_days_are_searched_every_30_minutes(world):
    worker = world.worker()
    for minutes in (0, 29, 1):
        world.now += minutes * MINUTE
        worker.tick()
    assert world.photo_windows == [(START - timedelta(days=3), START), (world.now - timedelta(days=3), world.now)]


def test_a_map_is_asked_for_in_the_afternoon_once(world, db):
    world.now = datetime(2026, 12, 28, 11, 59, tzinfo=UTC)
    worker = world.worker()
    work(worker)
    assert world.read == ["S3-2026-12-26", "S3-2026-12-27"]
    world.now += timedelta(hours=1)
    work(worker)
    work(world.worker())
    assert world.read == ["S3-2026-12-26", "S3-2026-12-27", "S3-2026-12-28"]
    assert db.image("S3-2026-12-28")["sea_area_km2"] > 50_000


def test_radar_goes_first(world):
    world.catalogue, world.photos = [picture(1), picture(2)], [photo(7), photo(8)]
    world.now = datetime(2026, 12, 28, 11, tzinfo=UTC)
    worker = world.worker()
    assert worker.tick() is True
    assert world.fetched == [picture(1).image_id] and world.read == ["S3-2026-12-26", photo(7).image_id]
    assert worker.tick() is True
    assert len(world.fetched) == len(world.checked) == 2 and len(world.read) == 4
    assert worker.tick() is False


def test_types_are_named_after_each_image(world):
    world.catalogue, world.photos = [picture(1)], [photo(8)]
    world.worker().tick()
    assert world.named == [picture(1).captured_at, datetime(2026, 12, 26, 7, 12, tzinfo=UTC), photo(8).captured_at]


def test_trouble_with_the_names_stops_nothing(world, db):
    world.photos, world.name_problem = [photo(8)], ValueError("secret detail")
    work(world.worker())
    assert db.image(photo(8).image_id)["status"] == "stored"
    assert db.worker_status()["last_error"] == "The types of the finds could not be named: ValueError"


def test_a_photo_that_cannot_be_read_is_tried_again(world, db):
    world.photos, world.photo_problem = [photo(8)], PhotoError("The photo archive did not answer (HTTP 503).")
    worker = world.worker()
    work(worker)
    row = db.image(photo(8).image_id)
    assert (row["status"], row["attempts"], row["last_error"]) == ("waiting", 1, str(world.photo_problem))
    world.photo_problem = None
    world.now += 10 * MINUTE
    work(worker)
    assert db.image(photo(8).image_id)["status"] == "stored"


def test_a_photo_archive_that_is_away_never_stops_radar(world, db):
    world.catalogue, world.list_problem = [picture(1)], PhotoError("The photo archive did not answer (HTTP 503).")
    work(world.worker())
    assert db.count_images() == {"stored": 1}
    assert db.worker_status()["last_error"] == "The photo archive did not answer (HTTP 503)."


def test_an_unexpected_error_leaks_nothing(world, db):
    world.photos, world.list_problem = [photo(8)], ValueError("secret detail")
    work(world.worker())
    assert db.worker_status()["last_error"] == "The photo search failed: ValueError"
    world.list_problem, world.photo_problem = None, ValueError("secret detail")
    work(world.worker())
    assert db.image(photo(8).image_id)["last_error"] == "Unexpected error: ValueError"


def test_maps_wait_while_copernicus_is_away(world, db):
    world.photos, world.map_problem = [photo(8)], ServiceError("Copernicus refused the login", 0.0)
    worker = world.worker()
    work(worker)
    row = db.image("S3-2026-12-26")
    assert (row["status"], row["attempts"], row["next_try_at"]) == ("waiting", 0, START + 30 * MINUTE)
    assert len(world.read) == 2 and db.image(photo(8).image_id)["status"] == "stored"       # photos do not need Copernicus
    world.map_problem = None
    world.now += 30 * MINUTE
    work(worker)
    assert db.count_images(source="map") == {"stored": 3}


def test_a_day_that_copernicus_cannot_make_is_given_up(world, db):
    world.map_problem = RadarError("Copernicus has no map of 2026-12-26 yet.", 7.5)
    worker = world.worker()
    for _ in range(40):
        work(worker)
        world.now += HOUR
    assert db.image("S3-2026-12-26")["status"] == "failed" and db.image("S3-2026-12-26")["units_spent"] == 5 * 7.5


def test_the_quota_stops_maps_but_not_photos(world, db):
    store_image(db, "S1A_ANOTHER", START - HOUR, START)
    db._run("UPDATE images SET units_spent = %s", (MONTHLY_UNITS,))
    world.photos = [photo(8)]
    work(world.worker())
    assert world.read == [photo(8).image_id]
    assert db.worker_status()["last_error"] == "Monthly Copernicus quota reached."


def test_no_photo_is_read_without_a_place_to_keep_it(world, db):
    world.photos, world.files_problem = [photo(8)], FileError("no bucket")
    work(world.worker())
    assert world.read == [] and db.image(photo(8).image_id)["attempts"] == 0


def test_an_interrupted_photo_is_put_back(world, db):
    world.photos, world.photo_problem = [photo(8)], worker_module.Stopped()
    with pytest.raises(worker_module.Stopped):
        work(world.worker())
    row = db.image(photo(8).image_id)
    assert (row["status"], row["attempts"]) == ("waiting", 0)


@pytest.mark.parametrize("setting, photos, maps", [
    ({"PHOTOS": "off"}, False, True), ({"MAPS": "off"}, True, False), ({"SENTINEL_1": "off"}, True, True),
    ({"CDSE_CLIENT_ID": ""}, True, False), ({"PHOTOS": "On", "MAPS": " on "}, True, True)])
def test_photos_and_maps_can_be_switched_off(world, db, monkeypatch, setting, photos, maps):
    for name, value in setting.items():
        monkeypatch.setenv(name, value)
    world.photos = [photo(8)]
    work(world.worker())
    status = db.worker_status()
    assert (status["photos"], status["maps"]) == (photos, maps)
    assert (photo(8).image_id in world.read, "S3-2026-12-28" in world.read, bool(world.photo_windows)) == (photos, maps, photos)


def test_without_the_network_there_are_no_photos(world, db, monkeypatch):
    monkeypatch.setattr(worker_module, "load", lambda name: None)
    monkeypatch.setattr(worker_module, "CHECKSUMS", {"photo": "ab"})
    world.photos = [photo(8)]
    work(world.worker())
    assert world.photo_windows == [] and not db.worker_status()["photos"]
    assert db.worker_status()["last_error"] == "The network for photos cannot be used, so photos are switched off."


def test_a_network_that_is_not_there_yet_is_no_problem(world, db, monkeypatch):
    """Otherwise its message would hide the real problems, every half an hour."""
    monkeypatch.setattr(worker_module, "load", lambda name: None)
    monkeypatch.setattr(worker_module, "CHECKSUMS", {})
    world.worker().tick()
    assert not db.worker_status()["photos"] and db.worker_status()["last_error"] is None


def test_a_radar_network_that_cannot_be_used_is_reported(world, db, monkeypatch):
    real = worker_module.load
    monkeypatch.setattr(worker_module, "load", lambda name: None if name == "radar" else real(name))
    monkeypatch.setattr(worker_module, "CHECKSUMS", {"photo": "ab", "radar": "cd"})
    world.worker().tick()
    assert db.worker_status()["last_error"] == "The network for radar images cannot be used, so the fixed rules look for slicks."


def test_a_photo_that_was_processed_twice_is_read_once(world, db):
    """The archive sometimes gets the same photo again hours later, with another number of the processing."""
    first = photo(8)
    again = replace(first, image_id=first.image_id[:-15] + "20261229T235959")
    world.photos = [first]
    worker = world.worker()
    work(worker)
    world.photos = [first, again]
    world.now += timedelta(hours=1)
    work(worker)
    assert db.image(again.image_id) is None and world.read.count(first.image_id) == 1


@pytest.mark.parametrize("name", ["PHOTOS", "MAPS"])
def test_an_unclear_setting_is_reported(world, db, monkeypatch, name):
    monkeypatch.setenv(name, "no")
    world.worker().tick()
    assert db.worker_status()["last_error"] == f"{name} must be on or off. Until then it counts as on."
    assert db.worker_status()[name.lower()]


def test_a_past_period_also_gets_its_photos_and_maps(world, db):
    old = START - timedelta(days=400)
    start, end = old.replace(hour=0), old.replace(hour=0) + timedelta(days=2)
    world.photos = [photo(8, old)]
    world.worker().run_period(start, end)
    assert world.photo_windows == [(start, end)]
    assert world.read == [f"S3-{old:%Y-%m-%d}", f"S3-{old + timedelta(days=1):%Y-%m-%d}", photo(8).image_id]
    assert db.count_images((start, end), "map") == {"stored": 2}


def test_a_period_that_ends_today_leaves_out_the_map_of_today(world):
    world.now = datetime(2026, 12, 28, 9, tzinfo=UTC)
    world.worker().run_period(datetime(2026, 12, 27, tzinfo=UTC), datetime(2026, 12, 29, tzinfo=UTC))
    assert world.read == ["S3-2026-12-27"]


def test_the_command_counts_photos_and_maps(world, monkeypatch, capsys, database_url):
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(worker_module, "Worker", lambda db: world.worker())
    world.photos, world.photo_problem = [photo(8)], PhotoError("The photo archive did not answer (HTTP 503).")
    with pytest.raises(SystemExit) as ended:
        main(["--from", "2026-12-28", "--to", "2026-12-29"])
    printed = capsys.readouterr().out
    assert "Photos: 1 waiting" in printed and "Maps: 1 stored" in printed
    assert "still waiting" in str(ended.value)


def test_the_real_readers_are_used(db, world, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(worker_module, "check_photo", lambda *given: (asked.append(given), result())[1])
    monkeypatch.setattr(worker_module, "check_day", lambda *given: (asked.append(given), DayRead(result(), START, 8.5))[1])
    readers = worker_module.Worker(db).readers
    image = {"image_id": photo(8).image_id, "captured_at": START}
    assert readers["photo"](image, tmp_path, tmp_path / "x.tif") == DayRead(result(), START, 0.0)
    assert readers["map"]({"image_id": "S3-2026-12-26", "captured_at": START}, tmp_path, tmp_path / "x.tif").units_spent == 8.5
    assert asked[0][0] == photo(8).image_id and asked[0][1].name == "photo-net-9" and asked[0][2:] == (tmp_path, tmp_path / "x.tif")
    assert asked[1] == (date(2026, 12, 26), tmp_path / "x.tif")
