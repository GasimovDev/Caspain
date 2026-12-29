"""
The worker: finds new radar images, downloads them, looks for possible slicks in them, does the
same with colour photos and daily maps of the water, forecasts where confirmed oil can go, and
keeps the weather fresh.

    python -m src.worker                                      runs until it is stopped
    python -m src.worker --from 2025-08-16 --to 2025-08-18    fetches a past period and ends

It is a program of its own next to the API, so a slow download never slows an answer. Both
use the same database. All its state is there, so it can be stopped at any moment, and a
second one can run beside it.

With SENTINEL_1=off it leaves Copernicus alone, and only looks through the images that others
send to the API. PHOTOS=off and MAPS=off do the same for the photos and the maps.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import tempfile
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from src.detection.check import CheckError, check_image
from src.detection.conditions import ConditionsError, WeatherNotReady
from src.detection.day_map import DayRead, check_day
from src.detection.evidence import name_finds
from src.detection.network import CHECKSUMS, load
from src.detection.photo import check_photo
from src.forecasting.run import make_forecast
from src.images import files
from src.images.catalogue import CatalogueError, CatalogueImage, Found, find_images, search_window
from src.images.ocean_colour import list_days
from src.images.radar import FetchResult, LoginError, RadarError, ServiceError, fetch_image, has_login
from src.images.sentinel2 import PhotoError, list_photos
from src.ingestion.weather_ingest import ingest_weather
from src.pipeline.bootstrap import run_full_refresh
from src.storage.db import Database, DatabaseError, open_database

logger = logging.getLogger("Worker")

SEARCH_EVERY = timedelta(minutes=30)
REFRESH_EVERY = timedelta(seconds=max(60, int(os.environ.get("REFRESH_INTERVAL_SECONDS", "3600"))))
REST_SECONDS = 60
# How long to leave downloads alone when a setting is wrong, or Copernicus or the bucket is away.
PAUSE = timedelta(minutes=10)
# An image that Copernicus refused waits longer than that, so that another one goes first.
REFUSED_WAITS = 3 * PAUSE
# Seconds between tries to note a finished download. A database restart takes less than their sum.
NOTE_PAUSES = (5, 15, 40)
# Photos and maps appear within a day. Those of the days before are looked for again, in case something was away.
LOOK_BACK = timedelta(days=3)
# How long a forecast waits that could not be made, or for which NOAA has no newer wind yet.
FORECAST_WAITS = timedelta(minutes=30)
# Copernicus gives at least 10,000 processing units a month for free.
MONTHLY_UNITS = 9000


class Stopped(BaseException):
    """The program was asked to stop. Not an Exception, so nothing else catches it."""


def _switch(name: str) -> Tuple[bool, Optional[str]]:
    """Whether a setting is on, and what is wrong with it."""
    setting = os.environ.get(name, "").strip().lower()
    return setting != "off", None if setting in ("", "on", "off") else f"{name} must be on or off. Until then it counts as on."


def refresh_everything(db: Database) -> None:
    run_full_refresh(db)
    if ingest_weather(db)["status"] == "error":
        raise RuntimeError("no weather station could be read")


class Worker:
    def __init__(self, db: Database, clock: Optional[Callable[[], datetime]] = None,
                 find: Any = None, fetch: Any = None, check_files: Any = None, refresh: Any = None,
                 check: Any = None, forecast: Any = None):
        self._db = db
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._find = find or find_images
        self._fetch = fetch or fetch_image
        self._check_files = check_files or files.check
        self._refresh = refresh or refresh_everything
        self._check = check or check_image
        self._forecast = forecast or make_forecast
        self._forecast_waits: Dict[Tuple[Any, ...], datetime] = {}
        self._next_search = self._next_refresh = self._paused_until = datetime.min.replace(tzinfo=timezone.utc)
        self.problem: Optional[str] = None  # the last one that was reported
        self.sentinel_1, *wrong = _switch("SENTINEL_1")
        photos, wrong_photos = _switch("PHOTOS")
        maps, wrong_maps = _switch("MAPS")
        self._wrong_settings = [text for text in (*wrong, wrong_photos, wrong_maps) if text]
        networks = {name: load(name) for name in ("radar", "photo")}
        self.networks = {name: network.name for name, network in networks.items() if network}
        # Only a network that belongs to this version is missed.
        if photos and "photo" in CHECKSUMS and not networks["photo"]:
            self._wrong_settings.append("The network for photos cannot be used, so photos are switched off.")
        if "radar" in CHECKSUMS and not networks["radar"]:
            self._wrong_settings.append("The network for radar images cannot be used, so there is no second opinion on finds.")
        # What reads a photo or a map, and looks through it at once. The maps come from Copernicus, the photos do not.
        self.readers: Dict[str, Callable[[Dict[str, Any], Path, Path], DayRead]] = {}
        if maps and has_login():
            self.readers["map"] = lambda image, folder, target: check_day(
                date.fromisoformat(image["image_id"].removeprefix("S3-")), target)
        if photos and networks["photo"]:
            self.readers["photo"] = lambda image, folder, target: DayRead(
                check_photo(image["image_id"], networks["photo"], folder, target), image["captured_at"], 0.0)
        self.list_photos, self.name_finds = list_photos, name_finds
        # Copernicus may refuse everything, or fail on one image. We know which when another
        # image works: those refused before it are then to blame themselves.
        self._refused: Set[str] = set()
        self._to_blame: Set[str] = set()

    def run(self) -> None:
        logger.info("Worker started.")
        while True:
            try:
                busy = self.tick()
            except Exception as exc:  # for example the database restarting
                logger.exception("This round failed. The next one starts in a minute.")
                busy = False
                try:
                    self._report(f"The last round failed: {type(exc).__name__}")
                except Exception:
                    logger.warning("The database cannot be reached to report it.")
            if not busy:
                time.sleep(REST_SECONDS)

    def tick(self) -> bool:
        """Does what is due, with at most one radar image, one check, one forecast, one map and one photo. True if
        there may be more to do."""
        now = self._clock()
        self._db.worker_alive(now, self.sentinel_1, "photo" in self.readers, "map" in self.readers, self.networks)
        self._db.recover_stuck(now)
        if now >= self._next_search:
            self._next_search = now + SEARCH_EVERY
            for problem in self._wrong_settings:
                self._report(problem)
            if self.sentinel_1:
                self._search(now)
            self._list_others(now - LOOK_BACK, now)
        if now >= self._next_refresh:
            self._next_refresh = now + REFRESH_EVERY
            try:
                self._refresh(self._db)
            except Exception as exc:
                logger.exception("Refresh failed.")
                self._report(f"The weather and risk refresh failed: {type(exc).__name__}")
        busy = self._forecast_next()        # somebody confirmed oil and waits for it, so it comes first
        downloaded = self.sentinel_1 and self._download_next()
        busy = self._check_next() or downloaded or busy
        for source in self.readers:
            busy = self._read_next(source) or busy
        return busy

    def run_period(self, start: datetime, end: datetime) -> Dict[str, int]:
        """Fetches and checks the images taken in a period, also those given up before. Counts the
        downloads of radar images by status."""
        self._db.recover_stuck(self._clock())
        if self.sentinel_1:
            self._add(self._find(start, end))
        self._list_others(start, end)
        self._db.retry_failed(start, end)
        while self.sentinel_1 and self._download_next(period=(start, end)):
            pass
        while self._check_next(period=(start, end)):
            pass
        for source in self.readers:
            while self._read_next(source, period=(start, end)):
                pass
        return self._db.count_images((start, end))

    def _report(self, problem: str) -> None:
        """Shows a problem in the API. The log gets it once, not every minute."""
        if problem != self.problem:
            logger.warning(problem)
        self.problem = problem
        self._db.worker_problem(problem, self._clock())

    def _add(self, found: Found) -> int:
        if found.unreadable:
            self._report(f"{found.unreadable} catalogue entries could not be read. The log has their names.")
        return self._db.add_images(found.images)

    def _search(self, now: datetime) -> None:
        try:
            found = self._find(*search_window(self._db.worker_status()["last_search_at"], now))
        except CatalogueError as exc:
            self._report(str(exc))
            return
        except Exception as exc:
            logger.exception("Search failed.")
            self._report(f"The image search failed: {type(exc).__name__}")
            return
        new = self._add(found)
        self._db.search_done(now)
        logger.info(f"Catalogue searched: {len(found.images)} images, {new} new.")

    def _list_others(self, start: datetime, end: datetime) -> None:
        """Puts the photos and maps of a period on the list."""
        if "map" in self.readers:
            self._db.add_images(list_days(start, end, self._clock()), "map")
        if "photo" in self.readers:
            try:
                known = {_same_photo(name) for name in self._db.photos_between(start, end)}
                photos = [photo for photo in self.list_photos(start, end) if _same_photo(photo.image_id) not in known]
                new = self._db.add_images(photos, "photo")
                logger.info(f"Photo archive searched: {new} new.")
            except PhotoError as exc:
                self._report(str(exc))
            except Exception as exc:
                logger.exception("Photo search failed.")
                self._report(f"The photo search failed: {type(exc).__name__}")

    def _forecast_next(self) -> bool:
        """Makes one forecast that is due. True if another one is."""
        now = self._clock()
        self._forecast_waits = {key: until for key, until in self._forecast_waits.items() if until > now}
        due = {(incident["incident_id"], incident["made_at"], incident["size_km2"]): incident
               for incident in self._db.forecasts_due(now)}
        ready = [key for key in due if key not in self._forecast_waits]
        if not ready:
            return False
        name, problem, made = ready[0][0], None, False
        try:
            made = self._forecast(self._db, due[ready[0]], now)
        except ConditionsError as exc:
            problem = str(exc)
        except Exception as exc:
            logger.exception(f"{name}: no forecast.")
            problem = f"Unexpected error: {type(exc).__name__}"
        if problem:
            self._report(f"{name} has no new forecast: {problem}")
        if not made:
            self._forecast_waits[ready[0]] = now + FORECAST_WAITS
        return len(ready) > 1

    def _may_fetch(self, source: str, now: datetime, period: Optional[Tuple[datetime, datetime]]) -> bool:
        """Whether an image waits, and nothing is in the way of keeping it."""
        from_copernicus = source != "photo"
        if (from_copernicus and now < self._paused_until) or not self._db.image_waiting(now, period, source):
            return False
        if from_copernicus and self._db.units_this_month(now) >= MONTHLY_UNITS:
            self._report("Monthly Copernicus quota reached.")
            return False
        try:
            self._check_files()  # before spending units on pixels that cannot be kept
        except files.FileError as exc:
            self._pause(str(exc))
            return False
        return True

    def _read_next(self, source: str, period: Optional[Tuple[datetime, datetime]] = None) -> bool:
        """Reads one waiting photo or map and looks through it. False if none can be read right now."""
        now = self._clock()
        image = self._db.claim_image(now, period, source) if self._may_fetch(source, now, period) else None
        if image is None:
            return False
        name, units = image["image_id"], 0.0
        try:
            with tempfile.TemporaryDirectory(prefix=f"{source}-") as folder:
                path = Path(folder) / "result.tif"
                read = self.readers[source](image, Path(folder), path)
                units = read.units_spent
                saved = files.save(path, files.image_key(path, name, read.captured_at, source))
        except BaseException as exc:
            return self._not_stored(image, exc, getattr(exc, "units_spent", units))
        self._db.image_read(image, saved, units, read.found, self._clock(), read.captured_at)
        logger.info(f"{name} read: {read.found.result}, {len(read.found.patches)} finds, "
                    f"{read.found.checkable_share:.0%} of the sea could be judged.")
        self._name_finds(read.captured_at)
        return True

    def _name_finds(self, moment: datetime) -> None:
        """The new image may say more about the finds of about the same time."""
        try:
            self.name_finds(self._db, moment)
        except Exception as exc:
            logger.exception("Naming the types failed.")
            self._report(f"The types of the finds could not be named: {type(exc).__name__}")

    def _download_next(self, period: Optional[Tuple[datetime, datetime]] = None) -> bool:
        """Downloads one waiting image. False if nothing can be downloaded right now."""
        now = self._clock()
        image = self._db.claim_image(now, period) if self._may_fetch("radar", now, period) else None
        if image is None:
            return False

        units = 0.0
        try:
            with tempfile.TemporaryDirectory(prefix="radar-") as folder:
                path = Path(folder) / "image.tif"
                result = self._fetch(image, path)
                units = result.units_spent
                saved = files.save(path, files.image_key(path, image["image_id"], image["captured_at"]))
        except BaseException as exc:
            return self._not_stored(image, exc, getattr(exc, "units_spent", units))
        self._note_stored(image, saved, result)
        self._to_blame = (self._to_blame | self._refused) - {image["image_id"]}
        self._refused.clear()
        logger.info(f"{image['image_id']} stored: {saved.bytes / 1e6:.1f} MB, {units:.1f} units, "
                    f"{result.valid_share:.0%} of the watched sea visible.")
        return True

    def _note_stored(self, image: Dict[str, Any], saved: files.SavedFile, result: FetchResult) -> None:
        """A download costs money, so a database that is away for a moment must not waste it."""
        for pause in NOTE_PAUSES:
            try:
                return self._db.image_stored(image, saved, result, self._clock())
            except Exception as exc:
                logger.warning(f"{image['image_id']} is saved, but the database is away: {type(exc).__name__}")
                time.sleep(pause)
        self._db.image_stored(image, saved, result, self._clock())

    def _not_stored(self, image: Dict[str, Any], exc: BaseException, units: float) -> bool:
        """Decides what a failed download means. True if the next image can be tried right away."""
        name = image["image_id"]
        if not isinstance(exc, Exception):  # stopped in the middle
            self._db.release_image(image, units)
            raise exc
        if isinstance(exc, ServiceError) and name not in self._to_blame:
            if not isinstance(exc, LoginError):
                self._refused.add(name)
            self._db.release_image(image, units, next_try=self._clock() + REFUSED_WAITS)
            self._pause(str(exc))
            return False
        if isinstance(exc, (RadarError, PhotoError, files.FileError)):
            reason = str(exc)
            logger.warning(f"{name}: {reason}")
        else:
            reason = f"Unexpected error: {type(exc).__name__}"
            logger.error(name, exc_info=exc)
        if self._db.image_failed(image, reason, units, self._clock()):
            self._report(f"{name} was given up: {reason}")
        return True

    def _check_next(self, period: Optional[Tuple[datetime, datetime]] = None) -> bool:
        """Looks for possible slicks in one stored image. False if there is none to look through."""
        image = self._db.claim_check(self._clock(), period)
        if image is None:
            return False
        name = image["image_id"]
        try:
            self._check_files()
        except files.FileError as exc:  # not the image's fault
            self._db.release_check(image)
            self._report(str(exc))
            return False
        try:
            found = self._check(image)
        except Exception as exc:
            self._not_checked(image, exc)
            return True
        except BaseException:  # stopped in the middle
            self._db.release_check(image)
            raise
        self._db.check_done(image, found, self._clock())
        logger.info(f"{name} checked: {found.result}, {len(found.patches)} patches, "
                    f"{found.checkable_share:.0%} of the sea could be judged.")
        self._name_finds(image["captured_at"])
        return True

    def _not_checked(self, image: Dict[str, Any], exc: Exception) -> None:
        name, now = image["image_id"], self._clock()
        if isinstance(exc, (CheckError, ConditionsError, files.FileError)):
            reason = str(exc)
            logger.warning(f"{name} not checked: {reason}")
        else:
            reason = f"Unexpected error: {type(exc).__name__}"
            logger.error(name, exc_info=exc)
        later = self._db.check_postponed if isinstance(exc, WeatherNotReady) else self._db.check_failed
        if later(image, reason, now):
            self._report(f"{name} could not be checked: {reason}")

    def _pause(self, problem: str) -> None:
        self._report(problem)
        self._paused_until = self._clock() + PAUSE


def _same_photo(image_id: str) -> Tuple[str, str, str]:
    """Satellite, time and tile. A photo that was processed again keeps them, and gets another ID."""
    parts = image_id.split("_")
    return parts[0], parts[2], parts[5]


def what_is_missing(counts: Dict[str, int], problem: Optional[str],
                    checks: Optional[Dict[str, int]] = None) -> Optional[str]:
    """What to tell the person who asked for a past period, or None if all of it is stored and checked."""
    checks = checks or {}
    if counts.get("waiting"):
        return (f"{problem or 'Some images could not be downloaded yet.'}\nThe images that are still waiting are "
                "fetched by the running worker, or by the same command later.")
    if counts.get("fetching"):
        return "The running worker is still fetching some of these images."
    if counts.get("failed"):
        return "Some images were given up. The reasons are in /api/v1/images?status=failed."
    if checks.get("waiting"):
        return "Some images could not be checked yet. The running worker or the same command does it later."
    if checks.get("checking"):
        return "The running worker is still checking some of these images."
    if checks.get("failed"):
        return "Some images could not be checked. The reasons are in /api/v1/images."
    return None


def _stop(number: int, frame: Any) -> None:
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, signal.SIG_IGN)  # let the clean-up finish
    raise Stopped


def _day(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)


def main(arguments: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m src.worker", description="Finds, downloads and checks radar images.")
    parser.add_argument("--from", dest="start", type=_day, metavar="YYYY-MM-DD",
                        help="fetch a past period once: its first day (UTC)")
    parser.add_argument("--to", dest="end", type=_day, metavar="YYYY-MM-DD",
                        help="the day after its last day (UTC)")
    options = parser.parse_args(arguments)
    if (options.start is None) != (options.end is None) or (options.start and options.start >= options.end):
        parser.error("give both --from and --to, with --to after --from")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: [%(name)s] %(message)s")
    try:
        db = open_database()
    except DatabaseError as exc:
        sys.exit(str(exc))
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, _stop)
    worker = Worker(db)
    try:
        if options.start is None:
            worker.run()
        counts = worker.run_period(options.start, options.end)
        checks = db.count_checks((options.start, options.end))
        others = {source: db.count_images((options.start, options.end), source) for source in worker.readers}
        if not worker.sentinel_1:
            print("Sentinel-1 is switched off by SENTINEL_1, so no images were fetched.")
        for title, numbers in (("Images", counts), ("Checks", checks), *((f"{name.title()}s", others[name]) for name in others)):
            print(f"{title}: " + (", ".join(f"{count} {state}" for state, count in numbers.items()) or "none"))
        everything = sum((Counter(numbers) for numbers in (counts, *others.values())), Counter())
        sys.exit(what_is_missing(everything, worker.problem, checks))
    except CatalogueError as exc:
        sys.exit(str(exc))
    except Stopped:
        logger.info("Worker stopped.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
