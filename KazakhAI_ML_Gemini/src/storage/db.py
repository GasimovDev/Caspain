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
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from src.detection.check import CheckResult
from src.images.catalogue import CatalogueImage
from src.images.files import SavedFile
from src.images.radar import FetchResult

logger = logging.getLogger("Storage")

MIGRATIONS = Path(__file__).resolve().parent / "migrations"
CONNECT_TIMEOUT_SECONDS = 5

# Names for the locks that let only one service at a time do a piece of work.
LOCK_MIGRATE = 1
LOCK_REFRESH = 2

# Waiting times after the first, second, third and fourth failed download of an image.
# Together they cover a day without Copernicus. After the fifth failure it is given up.
RETRY_AFTER = (timedelta(minutes=10), timedelta(hours=1), timedelta(hours=6), timedelta(hours=24))
STUCK_AFTER = timedelta(hours=1)

# The same for a failed check of an image. There are three attempts.
RETRY_CHECK_AFTER = (timedelta(minutes=10), timedelta(hours=1))
# A check without weather data uses up no attempt. It waits, but not forever.
POSTPONE_CHECK = timedelta(hours=1)
LONGEST_POSTPONED = timedelta(hours=48)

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
    def _save(self, table: str, columns: Sequence[str], row: Dict[str, Any], key: Sequence[str] = ()) -> None:
        """Inserts one row. With `key`, a row that already has that key is updated.

        Table and column names come from this file, never from a request.
        """
        query = (f"INSERT INTO {table} ({', '.join(columns)}) "
                 f"VALUES ({', '.join(['%s'] * len(columns))})")
        if key:
            updates = ", ".join(f"{c} = excluded.{c}" for c in columns if c not in key)
            query += f" ON CONFLICT ({', '.join(key)}) DO UPDATE SET {updates}"
        self._run(query, [row.get(c) for c in columns])

    def upsert_incident(self, incident: Dict[str, Any]) -> None:
        self._save("incidents", (
            "incident_id", "location_name", "coordinates_lat", "coordinates_lon",
            "pollution_type", "size_km2", "toxicity_score", "severity_index",
            "detection_confidence", "priority_score", "urgency_classification",
            "coastline_distance_m", "population_density_sqkm", "in_protected_ecosystem_zone",
            "economic_impact_estimate_usd", "forecast_spread_rate_km2_day", "status", "detected_at",
        ), incident, key=("incident_id",))

    def insert_forecast(self, frame: Dict[str, Any]) -> None:
        self._save("forecasts", (
            "incident_id", "horizon_week", "forecast_day", "centroid_lat", "centroid_lon",
            "dispersion_radius_km", "spread_area_km2", "remaining_mass_tons",
            "active_fraction", "beached_fraction", "confidence",
        ), frame)

    def delete_infrastructure_except(self, asset_ids: List[str]) -> None:
        """Deletes the assets that are no longer in the catalog, with their risk scores."""
        with self.transaction():
            for table in ("risk_scores", "infrastructure"):
                self._run(f"DELETE FROM {table} WHERE NOT asset_id = ANY(%s)", (asset_ids,))

    def upsert_infrastructure(self, asset: Dict[str, Any]) -> None:
        self._save("infrastructure", (
            "asset_id", "name", "category", "subcategory", "country",
            "coordinates_lat", "coordinates_lon", "replacement_value_usd", "description",
        ), asset, key=("asset_id",))

    def clear_risk_scores(self) -> None:
        self._run("DELETE FROM risk_scores")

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

    def add_images(self, images: Sequence[CatalogueImage]) -> int:
        """Lists images that are not listed yet, to be downloaded. Returns how many were new."""
        columns = [field.name for field in fields(CatalogueImage)]
        query = (f"INSERT INTO images ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))}) "
                 "ON CONFLICT (image_id) DO NOTHING")
        with self.transaction() as conn:
            return sum(
                conn.execute(query, [Jsonb(value) if isinstance(value, dict) else value
                                     for value in (getattr(image, c) for c in columns)]).rowcount
                for image in images)

    # ---------------------------------------------- the worker and its images
    # A download is one attempt at one image. It is identified by the row that
    # claim_image returned, so that a late result of an older attempt changes nothing.
    _SAME_ATTEMPT = "WHERE image_id = %s AND status = 'fetching' AND attempts = %s"

    @staticmethod
    def _ready(now: datetime, period: Optional[Period]) -> Tuple[str, List[Any]]:
        condition, params = "status = 'waiting' AND (next_try_at IS NULL OR next_try_at <= %s)", [now]
        if period:
            condition += " AND captured_at >= %s AND captured_at < %s"
            params += period
        return condition, params

    def image_waiting(self, now: datetime, period: Optional[Period] = None) -> bool:
        condition, params = self._ready(now, period)
        return self._one(f"SELECT 1 FROM images WHERE {condition} LIMIT 1", params) is not None

    def claim_image(self, now: datetime, period: Optional[Period] = None) -> Optional[Dict[str, Any]]:
        """Takes the oldest waiting image for one download attempt. No other worker gets it."""
        condition, params = self._ready(now, period)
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

    def retry_failed(self, start: datetime, end: datetime) -> None:
        """Gives downloads and checks of a period that were given up a new set of attempts."""
        with self.transaction():
            self._run("UPDATE images SET status = 'waiting', attempts = 0, next_try_at = NULL "
                      "WHERE status = 'failed' AND captured_at >= %s AND captured_at < %s", (start, end))
            self._run("UPDATE image_checks SET state = 'waiting', attempts = 0, next_try_at = NULL, "
                      "postponed_since = NULL WHERE state = 'failed' AND image_id IN "
                      "(SELECT image_id FROM images WHERE captured_at >= %s AND captured_at < %s)", (start, end))

    def count_images(self, period: Optional[Period] = None) -> Dict[str, int]:
        condition = "WHERE captured_at >= %s AND captured_at < %s" if period else ""
        rows = self._all(f"SELECT status, count(*) AS count FROM images {condition} "
                         "GROUP BY status ORDER BY status", period or ())
        return {row["status"]: row["count"] for row in rows}

    # ------------------------------------------------- the checks for possible slicks
    # As with downloads, a late result of an older attempt changes nothing.
    _SAME_CHECK = "WHERE image_id = %s AND state = 'checking' AND attempts = %s"

    def claim_check(self, now: datetime, period: Optional[Period] = None) -> Optional[Dict[str, Any]]:
        """Takes the newest stored image that waits for its check. No other worker gets it.

        Returns the image, with the number of this attempt as `check_attempts`.
        """
        condition, params = "c.state = 'waiting' AND (c.next_try_at IS NULL OR c.next_try_at <= %s)", [now]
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
        """Keeps a result with its patches, in place of those of an earlier check."""
        name = image["image_id"]
        with self.transaction() as conn:
            noted = conn.execute(
                "UPDATE image_checks SET state = 'done', checked_at = %s, last_error = NULL, next_try_at = NULL, "
                "postponed_since = NULL, result = %s, checkable_share = %s, left_out = %s, wind_low_ms = %s, "
                f"wind_high_ms = %s, weather_source = %s, detector = %s {self._SAME_CHECK}",
                (now, found.result, found.checkable_share, Jsonb(found.left_out), found.wind_low_ms,
                 found.wind_high_ms, found.weather_source, found.detector, name, image["check_attempts"])).rowcount
            if not noted:
                return
            conn.execute("DELETE FROM patches WHERE image_id = %s", (name,))
            for patch in found.patches:
                row = {**asdict(patch), "image_id": name, "outline": Jsonb(patch.outline)}
                del row["picture"]
                self._save("patches", list(row), row)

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
        condition = "WHERE captured_at >= %s AND captured_at < %s" if period else ""
        rows = self._all(f"SELECT state, count(*) AS count FROM image_checks JOIN images USING (image_id) {condition} "
                         "GROUP BY state ORDER BY state", period or ())
        return {row["state"]: row["count"] for row in rows}

    def patches_of(self, image_id: str) -> List[Dict[str, Any]]:
        return self._all("SELECT * FROM patches WHERE image_id = %s ORDER BY score DESC, patch_id", (image_id,))

    # ------------------------------------------------------------- the worker itself
    def worker_status(self) -> Dict[str, Any]:
        return self._one("SELECT last_loop_at, last_search_at, last_error, last_error_at FROM worker_status")

    def worker_alive(self, now: datetime) -> None:
        self._run("UPDATE worker_status SET last_loop_at = %s", (now,))

    def search_done(self, now: datetime) -> None:
        self._run("UPDATE worker_status SET last_search_at = %s", (now,))

    def worker_problem(self, problem: str, now: datetime) -> None:
        self._run("UPDATE worker_status SET last_error = %s, last_error_at = %s", (problem, now))

    # ------------------------------------------------------------------- read
    def all_incidents(self) -> List[Dict[str, Any]]:
        return self._all("SELECT * FROM incidents ORDER BY priority_score DESC NULLS LAST, "
                         "detected_at DESC NULLS LAST")

    def incident_by_id(self, incident_id: str) -> Optional[Dict[str, Any]]:
        return self._one("SELECT * FROM incidents WHERE incident_id = %s", (incident_id,))

    def forecasts_for(self, incident_id: str) -> List[Dict[str, Any]]:
        return self._all("SELECT * FROM forecasts WHERE incident_id = %s "
                         "ORDER BY horizon_week, forecast_day", (incident_id,))

    def all_assets(self) -> List[Dict[str, Any]]:
        return self._all("SELECT * FROM infrastructure ORDER BY category, name")

    def risk_scores(self, incident_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if incident_id:
            return self._all("SELECT * FROM risk_scores WHERE incident_id = %s "
                             "ORDER BY risk_score DESC", (incident_id,))
        return self._all("SELECT * FROM risk_scores ORDER BY risk_score DESC")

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
        conditions, params = ["TRUE"], []
        for condition, value in (("status = %s", status), ("captured_at >= %s", start), ("captured_at < %s", end),
                                 ("CASE c.state WHEN 'failed' THEN 'failed' ELSE r.result END = %s", result)):
            if value is not None:
                conditions.append(condition)
                params.append(value)
        return self._all(f"{self._IMAGES} WHERE {' AND '.join(conditions)} "
                         "ORDER BY captured_at DESC, image_id LIMIT %s", [*params, limit])

    def last_stored_image(self) -> Optional[Dict[str, Any]]:
        return self._one("SELECT * FROM images WHERE status = 'stored' ORDER BY captured_at DESC LIMIT 1")

    def units_this_month(self, now: datetime) -> float:
        """Copernicus processing units spent on images whose last download began this month (UTC)."""
        return self._one("SELECT coalesce(sum(units_spent), 0) AS units FROM images "
                         "WHERE started_at >= date_trunc('month', %s::timestamptz)", (now,))["units"]

    def stats(self) -> Dict[str, Any]:
        counts = self._one(
            "SELECT (SELECT count(*) FROM incidents) AS incidents, "
            "(SELECT count(*) FROM forecasts) AS forecast_frames, "
            "(SELECT count(*) FROM risk_scores) AS risk_scores, "
            "(SELECT count(*) FROM infrastructure) AS infrastructure_assets, "
            "(SELECT count(*) FROM weather_history) AS weather_records, "
            "(SELECT count(*) FROM images WHERE status = 'stored') AS radar_images, "
            "(SELECT count(*) FROM image_checks WHERE state = 'done') AS images_checked, "
            "(SELECT count(*) FROM image_checks WHERE state IN ('waiting', 'checking')) AS checks_waiting, "
            "(SELECT count(*) FROM image_checks WHERE state = 'failed') AS checks_failed, "
            "(SELECT count(*) FROM patches JOIN image_checks USING (image_id) WHERE state = 'done') "
            "AS possible_slicks, "
            "(SELECT coalesce(max(priority_score), 0) FROM incidents) AS max_priority_score")
        by_type = self._all("SELECT pollution_type, count(*) AS count FROM incidents GROUP BY pollution_type")
        return {
            **counts,
            "incidents_by_type": {row["pollution_type"]: row["count"] for row in by_type},
            # Nothing measures these yet. The names stay for the frontend.
            "anomaly_masks": 0,
            "energy_impacts": 0,
            "heatmap_cells": 0,
            "total_maintenance_savings_usd": None,
            "total_disruption_avoided_usd": None,
        }


def open_database() -> Database:
    """Opens the database named by DATABASE_URL and brings its tables up to date."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise DatabaseError("DATABASE_URL is not set.")
    database = Database(url)
    database.migrate()
    return database
