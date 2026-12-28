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
from dataclasses import fields
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from src.images.catalogue import CatalogueImage

logger = logging.getLogger("Storage")

MIGRATIONS = Path(__file__).resolve().parent / "migrations"
CONNECT_TIMEOUT_SECONDS = 5

# Names for the locks that let only one service at a time do a piece of work.
LOCK_MIGRATE = 1
LOCK_REFRESH = 2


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
            reason = str(exc).strip().splitlines()[-1]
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

    def image(self, image_id: str) -> Optional[Dict[str, Any]]:
        return self._one("SELECT * FROM images WHERE image_id = %s", (image_id,))

    def units_this_month(self) -> float:
        """Copernicus processing units spent on images whose last download began this month (UTC)."""
        return self._one("SELECT coalesce(sum(units_spent), 0) AS units FROM images "
                         "WHERE started_at >= date_trunc('month', now())")["units"]

    def stats(self) -> Dict[str, Any]:
        counts = self._one(
            "SELECT (SELECT count(*) FROM incidents) AS incidents, "
            "(SELECT count(*) FROM forecasts) AS forecast_frames, "
            "(SELECT count(*) FROM risk_scores) AS risk_scores, "
            "(SELECT count(*) FROM infrastructure) AS infrastructure_assets, "
            "(SELECT count(*) FROM weather_history) AS weather_records, "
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
