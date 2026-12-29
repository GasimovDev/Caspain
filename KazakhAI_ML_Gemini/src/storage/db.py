"""
PostgreSQL storage for the API and the worker.

Every method runs in a transaction of its own. To make several of them succeed or
fail together, call them inside `with db.transaction():`.
"""

from __future__ import annotations

import logging
import os
import threading
from contextlib import contextmanager
from dataclasses import asdict, fields
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from src.area.outlines import overlap
from src.detection.check import CheckResult, PossibleSlick
from src.detection.kind import Kind
from src.images.catalogue import CatalogueImage
from src.images.files import SavedFile
from src.images.radar import FetchResult

logger = logging.getLogger("Storage")

MIGRATIONS = Path(__file__).resolve().parent / "migrations"
CONNECT_TIMEOUT_SECONDS = 5

# Names for the locks that let only one service at a time do a piece of work.
LOCK_MIGRATE = 1
LOCK_REFRESH = 2
LOCK_REVIEW = 3   # answers, and the results of checks that replace patches

# Waiting times after the first, second, third and fourth failed download of an image.
# Together they cover a day without Copernicus. After the fifth failure it is given up.
RETRY_AFTER = (timedelta(minutes=10), timedelta(hours=1), timedelta(hours=6), timedelta(hours=24))
STUCK_AFTER = timedelta(hours=1)

# The same for a failed check of an image. There are three attempts.
RETRY_CHECK_AFTER = (timedelta(minutes=10), timedelta(hours=1))
# A check without weather data uses up no attempt. It waits, but not forever.
POSTPONE_CHECK = timedelta(hours=1)
LONGEST_POSTPONED = timedelta(hours=48)

# The drift forecast ends after this time. Later only a new image can tell where the oil is.
INCIDENT_ACTIVE = timedelta(hours=72)
# NOAA starts a run of its weather model every 6 hours, and the next one is complete about 5 hours after that.
NEW_WIND_AFTER = timedelta(hours=11)
# What the forecast writes into an incident.
CALCULATED = ("priority_score", "urgency_classification", "coastline_distance_m", "in_protected_ecosystem_zone", "priority_factors")
# A satellite takes the images of one pass within this time.
SAME_PASS = timedelta(minutes=10)
# What two different satellites see at one place within this time is most likely the same thing.
SAME_DAY = timedelta(hours=24)
# Daily maps show a bloom again and again. Within this time it stays one find.
SAME_BLOOM = timedelta(days=7)
GROWN = 2                       # times the area that was judged, then people are asked again
ANSWERS = ("oil", "algae", "muddy_water", "not_oil", "unsure")

Period = Tuple[datetime, datetime]  # from, up to but not including


class DatabaseError(RuntimeError):
    """The database cannot be used. The message is safe to log."""


def _check_address(url: str) -> None:
    """Refuses an address that PostgreSQL would misread.

    An unescaped @ or / moves part of the password into the host or the port, and
    from there into error messages.
    """
    try:
        parts = conninfo_to_dict(url)
        host, port = str(parts.get("host", "")), str(parts.get("port", "5432"))
        valid = "@" not in host and port.replace(",", "").isdigit()
    except psycopg.ProgrammingError:
        valid = False
    if not valid:
        raise DatabaseError("DATABASE_URL is not a valid PostgreSQL address. Percent-encode "
                            "special characters in the password.") from None


class Database:
    """A pool of connections to one PostgreSQL database."""

    def __init__(self, url: str):
        _check_address(url)
        try:
            psycopg.connect(url, connect_timeout=CONNECT_TIMEOUT_SECONDS).close()
        except psycopg.OperationalError as exc:
            reason = str(exc).strip().splitlines()[0]
            raise DatabaseError(f"The database in DATABASE_URL cannot be reached: {reason}") from None
        self._current = threading.local()
        self._pool = ConnectionPool(
            url, min_size=1, max_size=10, timeout=10, open=True, configure=self._configure,
            check=ConnectionPool.check_connection,
            kwargs={"row_factory": dict_row, "connect_timeout": CONNECT_TIMEOUT_SECONDS})

    @staticmethod
    def _configure(conn: psycopg.Connection) -> None:
        conn.execute("SET TIME ZONE 'UTC'")
        conn.commit()

    def close(self) -> None:
        self._pool.close()

    # ----------------------------------------------------------- transactions
    @contextmanager
    def _connection(self) -> Iterator[psycopg.Connection]:
        """The connection of the open transaction in this thread, or a fresh one."""
        conn = getattr(self._current, "conn", None)
        if conn is not None:
            yield conn
        else:
            with self._pool.connection() as conn:
                yield conn

    @contextmanager
    def transaction(self, lock: Optional[int] = None) -> Iterator[psycopg.Connection]:
        """Everything this thread does inside is kept together or undone together.

        With `lock`, other transactions that ask for the same lock wait until this
        one ends. Reading is never blocked.
        """
        outer = getattr(self._current, "conn", None)
        with self._connection() as conn, conn.transaction():
            if lock is not None:
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (lock,))
            self._current.conn = conn
            try:
                yield conn
            finally:
                self._current.conn = outer

    @contextmanager
    def snapshot(self) -> Iterator[None]:
        """Everything this thread reads inside is from the same moment, also if the worker stores something meanwhile."""
        with self.transaction() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            yield

    def _run(self, query: str, params: Sequence[Any] = ()) -> None:
        with self._connection() as conn:
            conn.execute(query, params)

    def _all(self, query: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        with self._connection() as conn:
            return conn.execute(query, params).fetchall()

    def _one(self, query: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        with self._connection() as conn:
            return conn.execute(query, params).fetchone()

    # ------------------------------------------------------------- migrations
    def migrate(self) -> List[str]:
        """Applies the migration files that this database does not have yet."""
        applied = []
        with self.transaction(lock=LOCK_MIGRATE) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                         "(name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            done = {row["name"] for row in conn.execute("SELECT name FROM schema_migrations")}
            for file in sorted(MIGRATIONS.glob("*.sql")):
                if file.name not in done:
                    conn.execute(file.read_text(encoding="utf-8"))
                    conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (file.name,))
                    applied.append(file.name)
        if applied:
            logger.info(f"Database migrated: {', '.join(applied)}")
        return applied

    # ------------------------------------------------------------------ write
    def _save(self, table: str, columns: Sequence[str], row: Dict[str, Any], key: Sequence[str] = ()) -> Dict[str, Any]:
        """Inserts one row and returns it. With `key`, a row that already has that key is updated.

        Table and column names come from this file, never from a request.
        """
        query = (f"INSERT INTO {table} ({', '.join(columns)}) "
                 f"VALUES ({', '.join(['%s'] * len(columns))})")
        if key:
            updates = ", ".join(f"{c} = excluded.{c}" for c in columns if c not in key)
            query += f" ON CONFLICT ({', '.join(key)}) DO UPDATE SET {updates}"
        return self._one(f"{query} RETURNING *", [row.get(c) for c in columns])

    def upsert_incident(self, incident: Dict[str, Any]) -> None:
        """Writes what people said. The numbers of the forecast stay as they are."""
        self._save("incidents", (
            "incident_id", "location_name", "coordinates_lat", "coordinates_lon",
            "pollution_type", "size_km2", "toxicity_score", "severity_index", "detection_confidence",
            "population_density_sqkm", "economic_impact_estimate_usd", "forecast_spread_rate_km2_day",
            "status", "detected_at", "image_id", "confirmed_by", "confirmed_at",
        ), incident, key=("incident_id",))

    def withdraw_incident(self, incident_id: str) -> None:
        self._run("UPDATE incidents SET status = 'withdrawn' WHERE incident_id = %s", (incident_id,))

    def forecasts_due(self, now: datetime) -> List[Dict[str, Any]]:
        """The oil incidents that need a forecast, or a newer one. Those without any come first, then the newest.

        Each has the `wind_run` and `made_at` of its last forecast. An old slick gets one forecast, because later
        only a new image can tell where the oil is.
        """
        return self._all(
            "SELECT i.*, f.wind_run, f.made_at FROM incidents i LEFT JOIN forecast_runs f USING (incident_id) "
            "WHERE i.status = 'confirmed' AND i.pollution_type = 'oil_hydrocarbon' "
            "AND (f.incident_id IS NULL OR (i.detected_at >= %s AND f.wind_run <= %s)) "
            "ORDER BY (f.incident_id IS NOT NULL), i.detected_at DESC, i.incident_id", (now - INCIDENT_ACTIVE, now - NEW_WIND_AFTER))

    def save_forecast(self, incident_id: str, run: Dict[str, Any], frames: Sequence[Dict[str, Any]] = (),
                      risks: Sequence[Dict[str, Any]] = (), numbers: Optional[Dict[str, Any]] = None) -> None:
        """Replaces the forecast of an incident, and what follows from it. `run` says how it was made, or why it could
        not be made, and `numbers` go into the incident."""
        with self.transaction():
            self.forget_forecast(incident_id)
            self._save("forecast_runs", ("incident_id", "made_at", "starts_at", "pieces", "wind_run", "wind_source", "under_ice", "shore",
                                         "places", "settings", "problem"), {
                "under_ice": False, **run, "incident_id": incident_id, "settings": Jsonb(run["settings"]),
                "shore": Jsonb(run.get("shore", [])), "places": Jsonb(run.get("places", []))})
            for frame in frames:
                self.insert_forecast({**frame, "incident_id": incident_id})
            for risk in risks:
                self.upsert_risk_score({**risk, "incident_id": incident_id})
            if numbers:
                values = {**numbers, "priority_factors": Jsonb(numbers["priority_factors"])}
                self._run(f"UPDATE incidents SET {', '.join(f'{column} = %s' for column in CALCULATED)} WHERE incident_id = %s",
                          (*(values[column] for column in CALCULATED), incident_id))

    def forget_forecast(self, incident_id: str) -> None:
        with self.transaction():
            for table in ("forecasts", "risk_scores", "forecast_runs"):
                self._run(f"DELETE FROM {table} WHERE incident_id = %s", (incident_id,))
            self._run(f"UPDATE incidents SET {', '.join(f'{column} = NULL' for column in CALCULATED)} WHERE incident_id = %s",
                      (incident_id,))

    def forecast_run(self, incident_id: str) -> Optional[Dict[str, Any]]:
        """How the forecast of an incident was made, with the shores and places that the oil could reach."""
        return self._one("SELECT * FROM forecast_runs WHERE incident_id = %s", (incident_id,))

    def insert_forecast(self, frame: Dict[str, Any]) -> None:
        areas = {name: frame.get(name) and Jsonb(frame[name]) for name in ("likely_area", "possible_area")}
        self._save("forecasts", (
            "incident_id", "horizon_week", "forecast_day", "hours", "centroid_lat", "centroid_lon",
            "dispersion_radius_km", "spread_area_km2", "remaining_mass_tons",
            "active_fraction", "beached_fraction", "confidence", "likely_area", "possible_area",
        ), {**frame, **areas})

    def delete_infrastructure_except(self, asset_ids: List[str]) -> None:
        """Deletes the assets that are no longer in the catalog, with their risk scores."""
        with self.transaction():
            for table in ("risk_scores", "infrastructure"):
                self._run(f"DELETE FROM {table} WHERE NOT asset_id = ANY(%s)", (asset_ids,))

    def upsert_infrastructure(self, asset: Dict[str, Any]) -> None:
        self._save("infrastructure", (
            "asset_id", "name", "category", "subcategory", "country",
            "coordinates_lat", "coordinates_lon", "replacement_value_usd", "description", "source",
        ), asset, key=("asset_id",))

    def upsert_risk_score(self, score: Dict[str, Any]) -> None:
        self._save("risk_scores", (
            "incident_id", "asset_id", "distance_km", "arrival_days", "threat_level",
            "risk_score", "inspection_priority", "computed_at",
        ), score, key=("incident_id", "asset_id"))

    def insert_weather(self, reading: Dict[str, Any]) -> None:
        self._save("weather_history", (
            "observed_at", "coordinates_lat", "coordinates_lon", "wind_speed_ms",
            "wind_direction_deg", "rainfall_mm", "air_temp_c", "sea_surface_temp_c", "source",
        ), reading)

    def add_images(self, images: Sequence[CatalogueImage], source: str = "radar") -> int:
        """Lists images that are not listed yet, to be downloaded. Returns how many were new."""
        columns = [field.name for field in fields(CatalogueImage)]
        query = (f"INSERT INTO images (source, {', '.join(columns)}) VALUES (%s, {', '.join(['%s'] * len(columns))}) "
                 "ON CONFLICT (image_id) DO NOTHING")
        with self.transaction() as conn:
            return sum(
                conn.execute(query, [source, *(Jsonb(value) if isinstance(value, dict) else value
                                               for value in (getattr(image, c) for c in columns))]).rowcount
                for image in images)

    def photos_between(self, start: datetime, end: datetime) -> List[str]:
        """The IDs of the listed photos of a period."""
        return [row["image_id"] for row in self._all("SELECT image_id FROM images WHERE source = 'photo' AND captured_at >= %s "
                                                     "AND captured_at < %s", (start, end))]

    def add_received(self, image: Dict[str, Any], saved: SavedFile, now: datetime) -> bool:
        """Keeps an image that was sent to us, and puts it in the queue for its check. False if it is there already."""
        row = {**image, "capture_ended_at": image["captured_at"], "published_at": now, "stored_at": now, "status": "stored",
               "footprint": Jsonb(image["footprint"]), "file_key": saved.key, "file_sha256": saved.sha256,
               "file_bytes": saved.bytes}
        return self._one(f"WITH stored AS (INSERT INTO images ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))}) "
                         "ON CONFLICT (image_id) DO NOTHING RETURNING image_id) "
                         "INSERT INTO image_checks (image_id) SELECT image_id FROM stored RETURNING image_id",
                         list(row.values())) is not None

    # ---------------------------------------------- the worker and its images
    # A download is one attempt at one image. It is identified by the row that
    # claim_image returned, so that a late result of an older attempt changes nothing.
    _SAME_ATTEMPT = "WHERE image_id = %s AND status = 'fetching' AND attempts = %s"

    @staticmethod
    def _ready(now: datetime, period: Optional[Period], source: str) -> Tuple[str, List[Any]]:
        condition, params = "source = %s AND status = 'waiting' AND (next_try_at IS NULL OR next_try_at <= %s)", [source, now]
        if period:
            condition += " AND captured_at >= %s AND captured_at < %s"
            params += period
        return condition, params

    def image_waiting(self, now: datetime, period: Optional[Period] = None, source: str = "radar") -> bool:
        condition, params = self._ready(now, period, source)
        return self._one(f"SELECT 1 FROM images WHERE {condition} LIMIT 1", params) is not None

    def claim_image(self, now: datetime, period: Optional[Period] = None,
                    source: str = "radar") -> Optional[Dict[str, Any]]:
        """Takes the oldest waiting image for one download attempt. No other worker gets it."""
        condition, params = self._ready(now, period, source)
        return self._one(
            "UPDATE images SET status = 'fetching', attempts = attempts + 1, started_at = %s "
            f"WHERE image_id = (SELECT image_id FROM images WHERE {condition} "
            "ORDER BY captured_at, image_id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *", [now, *params])

    def image_stored(self, image: Dict[str, Any], saved: SavedFile, result: FetchResult, now: datetime) -> None:
        """Notes the file, and puts the image in the queue for its check."""
        self._run("WITH stored AS (UPDATE images SET status = 'stored', stored_at = %s, last_error = NULL, next_try_at = NULL, "
                  "file_key = %s, file_sha256 = %s, file_bytes = %s, valid_share = %s, "
                  f"units_spent = units_spent + %s {self._SAME_ATTEMPT} RETURNING image_id) "
                  "INSERT INTO image_checks (image_id) SELECT image_id FROM stored ON CONFLICT DO NOTHING",
                  (now, saved.key, saved.sha256, saved.bytes, result.valid_share, result.units_spent,
                   image["image_id"], image["attempts"]))

    def image_read(self, image: Dict[str, Any], saved: SavedFile, units: float, found: CheckResult, now: datetime,
                   captured_at: Optional[datetime] = None) -> None:
        """Notes a photo or a map. It is looked through while it is read, so its finds come with it.
        Of a map the exact time is only known then."""
        image = {**image, "captured_at": captured_at or image["captured_at"]}
        with self.transaction(lock=LOCK_REVIEW) as conn:
            conn.execute("UPDATE images SET captured_at = %s, capture_ended_at = greatest(capture_ended_at, %s) "
                         "WHERE image_id = %s", (image["captured_at"], image["captured_at"], image["image_id"]))
            self.image_stored(image, saved, FetchResult(units, found.checkable_share), now)
            check = conn.execute("UPDATE image_checks SET state = 'checking', attempts = attempts + 1, started_at = %s "
                                 "WHERE image_id = %s AND state = 'waiting' RETURNING attempts", (now, image["image_id"])).fetchone()
            if check is not None:       # otherwise another worker was faster
                self.check_done({**image, "check_attempts": check["attempts"]}, found, now)

    def image_failed(self, image: Dict[str, Any], reason: str, units: float, now: datetime) -> bool:
        """Plans the next attempt, or gives the image up after the last one. True if it was given up."""
        last = image["attempts"] > len(RETRY_AFTER)
        next_try = None if last else now + RETRY_AFTER[image["attempts"] - 1]
        self._run("UPDATE images SET status = %s, next_try_at = %s, last_error = %s, "
                  f"units_spent = units_spent + %s {self._SAME_ATTEMPT}",
                  ("failed" if last else "waiting", next_try, reason, units, image["image_id"], image["attempts"]))
        return last

    def release_image(self, image: Dict[str, Any], units: float, next_try: Optional[datetime] = None) -> None:
        """Puts an image back as if the attempt had not happened, to be tried at `next_try` or right away."""
        self._run("UPDATE images SET status = 'waiting', attempts = attempts - 1, next_try_at = %s, "
                  f"units_spent = units_spent + %s {self._SAME_ATTEMPT}",
                  (next_try, units, image["image_id"], image["attempts"]))

    def recover_stuck(self, now: datetime) -> None:
        """Puts back images whose worker died in the middle of a download or a check."""
        limit = len(RETRY_AFTER) + 1
        self._run("UPDATE images SET next_try_at = NULL, "
                  "status = CASE WHEN attempts >= %s THEN 'failed' ELSE 'waiting' END, "
                  "last_error = CASE WHEN attempts >= %s THEN %s ELSE last_error END "
                  "WHERE status = 'fetching' AND started_at < %s",
                  (limit, limit, f"The download was interrupted {limit} times.", now - STUCK_AFTER))
        limit = len(RETRY_CHECK_AFTER) + 1
        self._run("UPDATE image_checks SET next_try_at = NULL, "
                  "state = CASE WHEN attempts >= %s THEN 'failed' ELSE 'waiting' END, "
                  "last_error = CASE WHEN attempts >= %s THEN %s ELSE last_error END "
                  "WHERE state = 'checking' AND started_at < %s",
                  (limit, limit, f"The check was interrupted {limit} times.", now - STUCK_AFTER))
        # A worker of an older version may have stored an image after the tables were changed.
        self._run("INSERT INTO image_checks (image_id) SELECT image_id FROM images WHERE status = 'stored' "
                  "ON CONFLICT DO NOTHING")
        # The same for patches without a picture. Nobody can judge them until their image is checked again.
        self._run("UPDATE image_checks c SET state = 'waiting', attempts = 0 WHERE state = 'done' AND EXISTS "
                  "(SELECT 1 FROM patches p WHERE p.image_id = c.image_id "
                  "AND NOT EXISTS (SELECT 1 FROM patch_pictures WHERE patch_id = p.patch_id) "
                  "AND NOT EXISTS (SELECT 1 FROM reviews WHERE patch_id = p.patch_id))")

    def retry_failed(self, start: datetime, end: datetime) -> None:
        """Gives downloads and checks of a period that were given up a new set of attempts."""
        with self.transaction():
            self._run("UPDATE images SET status = 'waiting', attempts = 0, next_try_at = NULL "
                      "WHERE status = 'failed' AND captured_at >= %s AND captured_at < %s", (start, end))
            self._run("UPDATE image_checks SET state = 'waiting', attempts = 0, next_try_at = NULL, "
                      "postponed_since = NULL WHERE state = 'failed' AND image_id IN "
                      "(SELECT image_id FROM images WHERE captured_at >= %s AND captured_at < %s)", (start, end))

    def count_images(self, period: Optional[Period] = None, source: str = "radar") -> Dict[str, int]:
        condition = "AND captured_at >= %s AND captured_at < %s" if period else ""
        rows = self._all(f"SELECT status, count(*) AS count FROM images WHERE source = %s {condition} "
                         "GROUP BY status ORDER BY status", (source, *(period or ())))
        return {row["status"]: row["count"] for row in rows}

    # ------------------------------------------------- the checks for possible slicks
    # As with downloads, a late result of an older attempt changes nothing.
    _SAME_CHECK = "WHERE image_id = %s AND state = 'checking' AND attempts = %s"

    def claim_check(self, now: datetime, period: Optional[Period] = None) -> Optional[Dict[str, Any]]:
        """Takes the newest stored image that waits for its check. No other worker gets it.

        Returns the image, with the number of this attempt as `check_attempts`.
        """
        condition, params = "i.source = 'radar' AND c.state = 'waiting' AND (c.next_try_at IS NULL OR c.next_try_at <= %s)", [now]
        if period:
            condition += " AND i.captured_at >= %s AND i.captured_at < %s"
            params += period
        return self._one(
            "UPDATE image_checks AS mine SET state = 'checking', attempts = mine.attempts + 1, started_at = %s "
            "FROM images WHERE images.image_id = mine.image_id AND mine.image_id = ("
            f"SELECT c.image_id FROM image_checks c JOIN images i USING (image_id) WHERE {condition} "
            "ORDER BY i.captured_at DESC, c.image_id LIMIT 1 FOR UPDATE OF c SKIP LOCKED) "
            "RETURNING images.*, mine.attempts AS check_attempts", [now, *params])

    def check_done(self, image: Dict[str, Any], found: CheckResult, now: datetime) -> None:
        """Keeps a result with its patches, in place of those of an earlier check that nobody judged."""
        name = image["image_id"]
        with self.transaction(lock=LOCK_REVIEW) as conn:
            noted = conn.execute(
                "UPDATE image_checks SET state = 'done', checked_at = %s, last_error = NULL, next_try_at = NULL, "
                "postponed_since = NULL, result = %s, checkable_share = %s, left_out = %s, wind_low_ms = %s, "
                f"wind_high_ms = %s, weather_source = %s, detector = %s {self._SAME_CHECK}",
                (now, found.result, found.checkable_share, Jsonb(found.left_out), found.wind_low_ms,
                 found.wind_high_ms, found.weather_source, found.detector, name, image["check_attempts"])).rowcount
            if not noted:
                return
            conn.execute("DELETE FROM patches WHERE image_id = %s AND NOT EXISTS "
                         "(SELECT 1 FROM reviews WHERE reviews.patch_id = patches.patch_id)", (name,))
            for patch in found.patches:
                if image.get("source") == "map" and self._judged_this_week(image, patch):
                    continue
                row = {**asdict(patch), "image_id": name, "outline": Jsonb(patch.outline), "type_reasons": Jsonb(patch.type_reasons)}
                png = row.pop("picture")
                number = self._save("patches", list(row), row)["patch_id"]
                self._save("patch_pictures", ("patch_id", "png"), {"patch_id": number, "png": png})

    def _judged_this_week(self, image: Dict[str, Any], patch: PossibleSlick) -> bool:
        """A bloom stays for weeks and is on every map, but people should judge it once a week, unless it has grown
        a lot. If nobody has answered for the earlier find at this place yet, the new one takes its place."""
        earlier = self._all(
            f"SELECT p.patch_id, p.outline, p.area_km2, r.answer FROM {self._JUDGED} WHERE i.source = 'map' AND i.image_id <> %s "
            "AND p.likely_type IN (%s, 'unknown') AND i.captured_at BETWEEN %s AND %s ORDER BY p.patch_id",
            (image["image_id"], patch.likely_type, image["captured_at"] - SAME_BLOOM, image["captured_at"] + SAME_BLOOM))
        there = [find for find in earlier if overlap(find["outline"], patch.outline)]
        judged = [find["area_km2"] for find in there if find["answer"]]
        if judged and patch.area_km2 < GROWN * max(judged):
            logger.info(f"{image['image_id']}: {patch.likely_type} on {patch.area_km2} km2 was already judged this week.")
            return True
        self._run("DELETE FROM patches WHERE patch_id = ANY(%s)", ([find["patch_id"] for find in there if not find["answer"]],))
        return False

    def finds_around(self, moment: datetime, apart: timedelta) -> List[Dict[str, Any]]:
        """All finds of about this time with their outlines, to name their type again."""
        return self._all(f"SELECT {self._FIND}, p.outline FROM {self._JUDGED} "
                         "WHERE i.captured_at BETWEEN %s AND %s ORDER BY p.patch_id", (moment - apart, moment + apart))

    def views_around(self, moment: datetime, apart: timedelta) -> List[Dict[str, Any]]:
        """The stored photos and maps of about this time, the closest first."""
        return self._all("SELECT image_id, source, captured_at, file_key, file_sha256, footprint FROM images "
                         "WHERE source <> 'radar' AND status = 'stored' AND captured_at BETWEEN %s AND %s "
                         "ORDER BY abs(extract(epoch FROM captured_at - %s)), image_id", (moment - apart, moment + apart, moment))

    def name_type(self, patch_id: int, kind: Kind) -> None:
        self._run("UPDATE patches SET likely_type = %s, type_confidence = %s, type_reasons = %s WHERE patch_id = %s",
                  (kind.type, kind.confidence, Jsonb(kind.reasons), patch_id))

    def check_failed(self, image: Dict[str, Any], reason: str, now: datetime) -> bool:
        """Plans the next attempt, or gives the check up after the last one. True if it was given up."""
        last = image["check_attempts"] > len(RETRY_CHECK_AFTER)
        next_try = None if last else now + RETRY_CHECK_AFTER[image["check_attempts"] - 1]
        self._run(f"UPDATE image_checks SET state = %s, next_try_at = %s, last_error = %s {self._SAME_CHECK}",
                  ("failed" if last else "waiting", next_try, reason, image["image_id"], image["check_attempts"]))
        return last

    def check_postponed(self, image: Dict[str, Any], reason: str, now: datetime) -> bool:
        """Tries again later without counting the attempt. True if the check was given up after two days."""
        since = now - LONGEST_POSTPONED
        row = self._one(
            "UPDATE image_checks SET attempts = attempts - 1, last_error = %s, next_try_at = %s, "
            "postponed_since = coalesce(postponed_since, %s), "
            "state = CASE WHEN postponed_since <= %s THEN 'failed' ELSE 'waiting' END "
            f"{self._SAME_CHECK} RETURNING state",
            (reason, now + POSTPONE_CHECK, now, since, image["image_id"], image["check_attempts"]))
        return row is not None and row["state"] == "failed"

    def release_check(self, image: Dict[str, Any]) -> None:
        """Puts a check back as if the attempt had not happened."""
        self._run(f"UPDATE image_checks SET state = 'waiting', attempts = attempts - 1 {self._SAME_CHECK}",
                  (image["image_id"], image["check_attempts"]))

    def count_checks(self, period: Optional[Period] = None) -> Dict[str, int]:
        condition = "AND captured_at >= %s AND captured_at < %s" if period else ""
        rows = self._all("SELECT state, count(*) AS count FROM image_checks JOIN images USING (image_id) "
                         f"WHERE source = 'radar' {condition} "
                         "GROUP BY state ORDER BY state", period or ())
        return {row["state"]: row["count"] for row in rows}

    def patches_of(self, image_id: str) -> List[Dict[str, Any]]:
        return self._all(f"SELECT p.*, {self._STATE} FROM {self._JUDGED} "
                         "WHERE p.image_id = %s ORDER BY p.score DESC, p.patch_id", (image_id,))

    # ------------------------------------------------- the patches that people judge
    # Every patch with its latest answer.
    _JUDGED = ("patches p JOIN images i USING (image_id) LEFT JOIN LATERAL (SELECT * FROM reviews "
               "WHERE patch_id = p.patch_id ORDER BY review_id DESC LIMIT 1) r ON TRUE")
    _STATE = "coalesce(r.answer, 'waiting') AS state, r.incident_id"
    # Without a picture nobody can judge a patch, so it is not offered.
    _CANDIDATE = "EXISTS (SELECT 1 FROM patch_pictures WHERE patch_id = p.patch_id)"
    _FIND = ("p.patch_id, p.image_id, p.centre_lat, p.centre_lon, p.area_km2, p.length_km, p.contrast_db, p.wind_ms, "
             f"p.score, p.likely_type, p.type_confidence, p.type_reasons, p.network_agrees, i.source, i.captured_at, i.platform, {_STATE}")
    _NEWEST = "ORDER BY i.captured_at DESC, p.score DESC, p.patch_id"

    def candidates(self, state: str = "waiting", start: Optional[datetime] = None, end: Optional[datetime] = None,
                   limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Patches in one state, or in "all" of them, without their outlines. The newest image comes first."""
        conditions, params = [self._CANDIDATE], []
        for condition, value in (("coalesce(r.answer, 'waiting') = %s", None if state == "all" else state),
                                 ("i.captured_at >= %s", start), ("i.captured_at < %s", end)):
            if value is not None:
                conditions.append(condition)
                params.append(value)
        return self._all(f"SELECT {self._FIND} FROM {self._JUDGED} WHERE {' AND '.join(conditions)} "
                         f"{self._NEWEST} LIMIT %s", [*params, limit])

    def incidents_beside(self, find: Dict[str, Any], answer: str) -> List[Dict[str, Any]]:
        """Finds of other images from the same day that people gave the same answer, with their incidents."""
        return self._all(f"SELECT p.outline, r.incident_id FROM {self._JUDGED} WHERE r.answer = %s AND i.platform <> %s "
                         "AND i.captured_at BETWEEN %s AND %s ORDER BY r.review_id",
                         (answer, find["platform"], find["captured_at"] - SAME_DAY, find["captured_at"] + SAME_DAY))

    def candidates_of_pass(self, captured_at: datetime, platform: str) -> List[Dict[str, Any]]:
        """The patches of all images that this satellite took on the same pass as the one of this time."""
        return self._all(f"SELECT {self._FIND} FROM {self._JUDGED} WHERE {self._CANDIDATE} "
                         f"AND i.captured_at BETWEEN %s AND %s AND i.platform = %s {self._NEWEST}",
                         (captured_at - SAME_PASS, captured_at + SAME_PASS, platform))

    def candidate(self, patch_id: int) -> Optional[Dict[str, Any]]:
        return self._one(f"SELECT {self._FIND}, p.outline FROM {self._JUDGED} "
                         f"WHERE {self._CANDIDATE} AND p.patch_id = %s", (patch_id,))

    def patches_of_incident(self, incident_id: str) -> List[Dict[str, Any]]:
        """The patches that belong to an incident by their latest answer. The largest comes first."""
        return self._all(f"SELECT {self._FIND}, p.outline, r.review_id, r.reviewer, r.reviewed_at "
                         f"FROM {self._JUDGED} WHERE r.incident_id = %s "
                         "ORDER BY p.area_km2 DESC, p.patch_id", (incident_id,))

    def picture_of(self, patch_id: int) -> Optional[bytes]:
        row = self._one("SELECT png FROM patch_pictures WHERE patch_id = %s", (patch_id,))
        return row and row["png"]

    def add_review(self, patch_id: int, reviewer: str, answer: str, note: Optional[str], incident_id: Optional[str],
                   now: datetime) -> None:
        self._run("INSERT INTO reviews (patch_id, reviewer, answer, note, incident_id, reviewed_at) "
                  "VALUES (%s, %s, %s, %s, %s, %s)", (patch_id, reviewer, answer, note, incident_id, now))

    def move_pieces(self, incident_id: str, to: str) -> None:
        """Puts the finds of one incident into another. The answers stay as they are."""
        self._run("UPDATE reviews SET incident_id = %s WHERE incident_id = %s", (to, incident_id))

    def reviews_of(self, patch_id: int) -> List[Dict[str, Any]]:
        """All answers about a patch, the latest first."""
        return self._all("SELECT * FROM reviews WHERE patch_id = %s ORDER BY review_id DESC", (patch_id,))

    def waiting_for_review(self) -> Dict[str, Any]:
        """How many patches wait for an answer, and when the one that waits longest was found."""
        return self._one("SELECT count(*) AS waiting, min(c.checked_at) AS oldest_waiting_at "
                         f"FROM {self._JUDGED} JOIN image_checks c USING (image_id) "
                         f"WHERE {self._CANDIDATE} AND r.answer IS NULL")

    # ------------------------------------------------------------- the worker itself
    def worker_status(self) -> Dict[str, Any]:
        return self._one("SELECT last_loop_at, last_search_at, last_error, last_error_at, sentinel_1, photos, maps, networks "
                         "FROM worker_status")

    def worker_alive(self, now: datetime, sentinel_1: bool = True, photos: bool = False, maps: bool = False,
                     networks: Optional[Dict[str, str]] = None) -> None:
        """Notes that the worker runs, what it looks for, and which trained networks it uses."""
        self._run("UPDATE worker_status SET last_loop_at = %s, sentinel_1 = %s, photos = %s, maps = %s, networks = %s",
                  (now, sentinel_1, photos, maps, Jsonb(networks or {})))

    def search_done(self, now: datetime) -> None:
        self._run("UPDATE worker_status SET last_search_at = %s", (now,))

    def worker_problem(self, problem: str, now: datetime) -> None:
        self._run("UPDATE worker_status SET last_error = %s, last_error_at = %s", (problem, now))

    # ------------------------------------------------------------------- read
    @staticmethod
    def _with_age(incident: Dict[str, Any]) -> Dict[str, Any]:
        """Answers "active" or "past" for an incident that is confirmed."""
        if incident["status"] == "confirmed":
            # A bloom is not asked about again for a week, so the answer counts that long.
            lasts = INCIDENT_ACTIVE if incident["pollution_type"] in (None, "oil_hydrocarbon") else SAME_BLOOM
            young = datetime.now(timezone.utc) - incident["detected_at"] <= lasts
            incident["status"] = "active" if young else "past"
        return incident

    def all_incidents(self, withdrawn: bool = False) -> List[Dict[str, Any]]:
        """The incidents that count, or only those that were withdrawn. The active ones come first."""
        rows = self._all("SELECT * FROM incidents WHERE (status = 'withdrawn') = %s "
                         "ORDER BY priority_score DESC NULLS LAST, detected_at DESC, incident_id", (withdrawn,))
        return sorted(map(self._with_age, rows), key=lambda incident: incident["status"] != "active")

    def incident_by_id(self, incident_id: str) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM incidents WHERE incident_id = %s", (incident_id,))
        return row and self._with_age(row)

    def forecasts_for(self, incident_id: str, areas: bool = False) -> List[Dict[str, Any]]:
        """The steps of a forecast. The outlines of the areas are large, so they come only when asked for."""
        return self._all("SELECT forecast_id, incident_id, horizon_week, forecast_day, hours, centroid_lat, centroid_lon, "
                         "dispersion_radius_km, spread_area_km2, remaining_mass_tons, active_fraction, beached_fraction, confidence"
                         f"{', likely_area, possible_area' if areas else ''} FROM forecasts WHERE incident_id = %s "
                         "ORDER BY horizon_week, forecast_day", (incident_id,))

    def forecasts_summary(self) -> Dict[str, Any]:
        """How many slicks have a forecast, how many wait for their first one, and how new the wind is."""
        return self._one(
            "SELECT (SELECT count(*) FROM forecast_runs WHERE problem IS NULL) AS made, "
            "(SELECT count(*) FROM incidents LEFT JOIN forecast_runs f USING (incident_id) WHERE status = 'confirmed' "
            "AND pollution_type = 'oil_hydrocarbon' AND f.incident_id IS NULL) AS waiting, "
            "(SELECT max(wind_run) FROM forecast_runs) AS newest_wind_run")

    def all_assets(self) -> List[Dict[str, Any]]:
        return self._all("SELECT * FROM infrastructure ORDER BY category, name")

    def risk_scores(self, incident_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """What threatens the assets: from one incident, or from all that are active, because nobody knows where the oil
        of an old one is."""
        query = "SELECT r.*, i.detected_at FROM risk_scores r JOIN incidents i USING (incident_id)"
        if incident_id:
            return self._all(f"{query} WHERE incident_id = %s ORDER BY risk_score DESC, asset_id", (incident_id,))
        return self._all(f"{query} WHERE i.detected_at >= %s ORDER BY risk_score DESC, asset_id", (_active_since(),))

    def weather(self, limit: int) -> List[Dict[str, Any]]:
        return self._all("SELECT * FROM weather_history ORDER BY observed_at DESC, record_id "
                         "LIMIT %s", (limit,))

    # An image with its check. Only a finished check has a result, so that numbers of an
    # earlier one are never taken for those of a check that waits again.
    _IMAGES = """
        SELECT images.*, c.state AS check_state, c.last_error AS check_error, r.result, r.checkable_share, r.left_out,
               r.wind_low_ms, r.wind_high_ms, r.weather_source, r.detector, r.checked_at, r.possible_slick_count
        FROM images
        LEFT JOIN image_checks c USING (image_id)
        LEFT JOIN (SELECT *, (SELECT count(*) FROM patches WHERE patches.image_id = image_checks.image_id)
                          AS possible_slick_count
                   FROM image_checks WHERE state = 'done') r USING (image_id)"""

    def image(self, image_id: str) -> Optional[Dict[str, Any]]:
        return self._one(f"{self._IMAGES} WHERE image_id = %s", (image_id,))

    def images(self, status: Optional[str], start: Optional[datetime], end: Optional[datetime],
               limit: int, result: Optional[str] = None) -> List[Dict[str, Any]]:
        """Images by capture time, newest first. A filter that is None is not applied.

        `result` is one of a finished check, or "failed" for checks that were given up.
        """
        conditions, params = ["source = 'radar'"], []
        for condition, value in (("status = %s", status), ("captured_at >= %s", start), ("captured_at < %s", end),
                                 ("CASE c.state WHEN 'failed' THEN 'failed' ELSE r.result END = %s", result)):
            if value is not None:
                conditions.append(condition)
                params.append(value)
        return self._all(f"{self._IMAGES} WHERE {' AND '.join(conditions)} "
                         "ORDER BY captured_at DESC, image_id LIMIT %s", [*params, limit])

    def last_stored_image(self, source: str = "radar") -> Optional[Dict[str, Any]]:
        return self._one("SELECT * FROM images WHERE status = 'stored' AND source = %s "
                         "ORDER BY captured_at DESC LIMIT 1", (source,))

    def units_this_month(self, now: datetime) -> float:
        """Copernicus processing units spent on images whose last download began this month (UTC)."""
        return self._one("SELECT coalesce(sum(units_spent), 0) AS units FROM images "
                         "WHERE started_at >= date_trunc('month', %s::timestamptz)", (now,))["units"]

    def satellites(self) -> List[Dict[str, Any]]:
        """For each satellite its stored images, and what people said about the finds in them."""
        answers = ("waiting", *ANSWERS)
        counts = ", ".join(f"count(*) FILTER (WHERE coalesce(r.answer, 'waiting') = '{answer}') AS {answer}"
                           for answer in answers)
        finds = {row.pop("platform"): row for row in self._all(
            f"SELECT i.platform, {counts} FROM {self._JUDGED} WHERE {self._CANDIDATE} GROUP BY i.platform")}
        rows = self._all(
            "SELECT i.platform, count(*) AS images, count(*) FILTER (WHERE c.state = 'done') AS images_checked, "
            "max(i.captured_at) AS last_image_at FROM images i LEFT JOIN image_checks c USING (image_id) "
            "WHERE i.status = 'stored' AND i.source = 'radar' GROUP BY i.platform ORDER BY i.platform")
        return [{**row, "finds": finds.get(row["platform"], dict.fromkeys(answers, 0))} for row in rows]

    def _agreement(self) -> Dict[str, Any]:
        """Patches that two or more people judged, and those where the latest answers of all of them agree."""
        return self._one(
            "SELECT count(*) AS answered_by_two, count(*) FILTER (WHERE answers = 1) AS two_agree FROM ("
            "SELECT count(DISTINCT answer) AS answers FROM (SELECT DISTINCT ON (patch_id, reviewer) patch_id, answer "
            "FROM reviews ORDER BY patch_id, reviewer, review_id DESC) latest "
            "GROUP BY patch_id HAVING count(*) >= 2) judged")

    def stats(self) -> Dict[str, Any]:
        counts = self._one(
            "SELECT (SELECT count(*) FROM incidents WHERE status = 'confirmed') AS incidents, "
            "(SELECT count(*) FROM forecasts) AS forecast_frames, "
            "(SELECT count(*) FROM risk_scores) AS risk_scores, "
            "(SELECT count(*) FROM infrastructure) AS infrastructure_assets, "
            "(SELECT count(*) FROM weather_history) AS weather_records, "
            "(SELECT count(*) FROM images WHERE status = 'stored' AND source = 'radar') AS radar_images, "
            "(SELECT count(*) FROM images WHERE status = 'stored' AND source = 'photo') AS colour_photos, "
            "(SELECT count(*) FROM images WHERE status = 'stored' AND source = 'map') AS daily_maps, "
            "(SELECT count(*) FROM image_checks JOIN images USING (image_id) WHERE source = 'radar' AND state = 'done') AS images_checked, "
            "(SELECT count(*) FROM image_checks JOIN images USING (image_id) WHERE source = 'radar' AND state IN ('waiting', 'checking')) AS checks_waiting, "
            "(SELECT count(*) FROM image_checks JOIN images USING (image_id) WHERE source = 'radar' AND state = 'failed') AS checks_failed, "
            "(SELECT count(*) FROM patches JOIN image_checks USING (image_id) JOIN images USING (image_id) "
            "WHERE source = 'radar' AND state = 'done') "
            "AS possible_slicks, "
            "(SELECT coalesce(max(priority_score), 0) FROM incidents WHERE status = 'confirmed' AND detected_at >= %s) "
            "AS max_priority_score", (_active_since(),))
        by_type = self._all("SELECT pollution_type, count(*) AS count FROM incidents WHERE status = 'confirmed' "
                            "GROUP BY pollution_type")
        states = dict.fromkeys(("waiting", *ANSWERS), 0)
        for row in self._all("SELECT coalesce(r.answer, 'waiting') AS state, count(*) AS count "
                             f"FROM {self._JUDGED} WHERE {self._CANDIDATE} GROUP BY 1"):
            states[row["state"]] = row["count"]
        return {
            **counts,
            **{f"candidates_{state}": count for state, count in states.items()},
            **self._agreement(),
            "incidents_by_type": {row["pollution_type"]: row["count"] for row in by_type},
            # Nothing measures these yet. The names stay for the frontend.
            "anomaly_masks": 0,
            "energy_impacts": 0,
            "heatmap_cells": 0,
            "total_maintenance_savings_usd": None,
            "total_disruption_avoided_usd": None,
        }


def _active_since() -> datetime:
    """An oil slick that was seen before this is past."""
    return datetime.now(timezone.utc) - INCIDENT_ACTIVE


def open_database() -> Database:
    """Opens the database named by DATABASE_URL and brings its tables up to date."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise DatabaseError("DATABASE_URL is not set.")
    database = Database(url)
    database.migrate()
    return database
