"""
The worker: finds new radar images, downloads them, and keeps weather and risk fresh.

    python -m src.worker                                      runs until it is stopped
    python -m src.worker --from 2025-08-16 --to 2025-08-18    fetches a past period and ends

It is a program of its own next to the API, so a slow download never slows an answer. Both
use the same database. All its state is there, so it can be stopped at any moment, and a
second one can run beside it.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.images import files
from src.images.catalogue import CatalogueError, find_images, search_window
from src.images.radar import LoginError, RadarError, fetch_image
from src.ingestion.weather_ingest import ingest_weather
from src.pipeline.bootstrap import run_full_refresh
from src.storage.db import Database, DatabaseError, open_database

logger = logging.getLogger("Worker")

SEARCH_EVERY = timedelta(minutes=30)
REFRESH_EVERY = timedelta(seconds=max(60, int(os.environ.get("REFRESH_INTERVAL_SECONDS", "3600"))))
REST_SECONDS = 60
# How long to leave downloads alone when a setting is wrong or the bucket is away.
PAUSE = timedelta(minutes=10)
# Copernicus gives 10,000 processing units a month for free.
MONTHLY_UNITS = 9000


class Stopped(BaseException):
    """The program was asked to stop. Not an Exception, so nothing else catches it."""


def refresh_everything(db: Database) -> None:
    run_full_refresh(db)
    if ingest_weather(db)["status"] == "error":
        raise RuntimeError("no weather station could be read")


class Worker:
    def __init__(self, db: Database, clock: Optional[Callable[[], datetime]] = None,
                 find: Any = None, fetch: Any = None, check_files: Any = None, refresh: Any = None):
        self._db = db
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._find = find or find_images
        self._fetch = fetch or fetch_image
        self._check_files = check_files or files.check
        self._refresh = refresh or refresh_everything
        self._next_search = self._next_refresh = self._paused_until = datetime.min.replace(tzinfo=timezone.utc)
        self.problem: Optional[str] = None  # the last one that was reported

    def run(self) -> None:
        logger.info("Worker started.")
        while True:
            try:
                busy = self.tick()
            except Exception:  # for example the database restarting
                logger.exception("This round failed. The next one starts in a minute.")
                busy = False
            if not busy:
                time.sleep(REST_SECONDS)

    def tick(self) -> bool:
        """Does what is due, and at most one download. True if there may be more to do."""
        now = self._clock()
        self._db.worker_alive(now)
        self._db.recover_stuck(now)
        if now >= self._next_search:
            self._next_search = now + SEARCH_EVERY
            self._search(now)
        if now >= self._next_refresh:
            self._next_refresh = now + REFRESH_EVERY
            try:
                self._refresh(self._db)
            except Exception as exc:
                logger.exception("Refresh failed.")
                self._report(f"The weather and risk refresh failed: {type(exc).__name__}")
        return self._download_next()

    def run_period(self, start: datetime, end: datetime) -> Dict[str, int]:
        """Fetches the images taken in a period, also those given up before. Counts them by status."""
        self._db.add_images(self._find(start, end))
        self._db.retry_failed(start, end)
        while self._download_next(period=(start, end)):
            pass
        return self._db.count_images((start, end))

    def _report(self, problem: str) -> None:
        """Shows a problem in the API. The log gets it once, not every minute."""
        if problem != self.problem:
            logger.warning(problem)
        self.problem = problem
        self._db.worker_problem(problem, self._clock())

    def _search(self, now: datetime) -> None:
        try:
            images = self._find(*search_window(self._db.worker_status()["last_search_at"], now))
        except CatalogueError as exc:
            self._report(str(exc))
            return
        except Exception as exc:
            logger.exception("Search failed.")
            self._report(f"The image search failed: {type(exc).__name__}")
            return
        new = self._db.add_images(images)
        self._db.search_done(now)
        logger.info(f"Catalogue searched: {len(images)} images, {new} new.")

    def _download_next(self, period: Optional[Tuple[datetime, datetime]] = None) -> bool:
        """Downloads one waiting image. False if nothing can be downloaded right now."""
        now = self._clock()
        if now < self._paused_until or not self._db.image_waiting(now, period):
            return False
        if self._db.units_this_month(now) >= MONTHLY_UNITS:
            self._report("Monthly Copernicus quota reached.")
            return False
        try:
            self._check_files()  # before spending units on pixels that cannot be kept
        except files.FileError as exc:
            self._pause(str(exc))
            return False
        image = self._db.claim_image(now, period)
        if image is None:  # another worker was faster
            return False

        units = 0.0
        try:
            with tempfile.TemporaryDirectory(prefix="radar-") as folder:
                path = Path(folder) / "image.tif"
                result = self._fetch(image, path)
                units = result.units_spent
                captured = image["captured_at"].astimezone(timezone.utc)
                saved = files.save(path, f"radar/{captured:%Y/%m}/{image['image_id']}.tif")
        except LoginError as exc:  # says nothing about the image
            self._db.release_image(image, exc.units_spent)
            self._pause(str(exc))
            return False
        except (RadarError, files.FileError) as exc:
            logger.warning(f"{image['image_id']}: {exc}")
            self._db.image_failed(image, str(exc), getattr(exc, "units_spent", units), self._clock())
        except Exception as exc:
            logger.exception(image["image_id"])
            self._db.image_failed(image, f"Unexpected error: {type(exc).__name__}", units, self._clock())
        except BaseException:  # stopped in the middle
            self._db.release_image(image, units)
            raise
        else:
            self._db.image_stored(image, saved, result, self._clock())
            logger.info(f"{image['image_id']} stored: {saved.bytes / 1e6:.1f} MB, {units:.1f} units, "
                        f"{result.valid_share:.0%} of the watched sea visible.")
        return True

    def _pause(self, problem: str) -> None:
        self._report(problem)
        self._paused_until = self._clock() + PAUSE


def _stop(number: int, frame: Any) -> None:
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, signal.SIG_IGN)  # let the clean-up finish
    raise Stopped


def _day(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)


def main(arguments: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m src.worker", description="Finds and downloads radar images.")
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
        print(", ".join(f"{count} {status}" for status, count in counts.items()) or "No images in this period.")
        if set(counts) - {"stored"}:
            sys.exit(worker.problem or "Not every image was stored. The reasons are in /api/v1/images.")
    except CatalogueError as exc:
        sys.exit(str(exc))
    except Stopped:
        logger.info("Worker stopped.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
