"""
Weather & rainfall ingestion (Backend Task 1).

Fetches live meteorological observations for a set of Caspian coastal reference
stations from Open-Meteo (wind speed, wind direction, rainfall, air temperature),
then persists them into the SQLite weather_history table.

Standard library only: uses `urllib.request` so no new dependency layer is added.
When a station cannot be read, nothing is stored for it.
"""

from __future__ import annotations

import json
import logging
import urllib.request
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

from src.storage.db import CaspianDatabase

logging.basicConfig(level=logging.INFO, format="%(levelname)s: [%(name)s] %(message)s")
logger = logging.getLogger("WeatherIngest")

# (station, lat, lon) reference points around the Caspian rim.
STATIONS: List[tuple] = [
    ("AKTAU", 43.65, 51.26),
    ("BAKU", 40.36, 49.85),
    ("TURKMENBASHI", 39.91, 53.0),
    ("MAKHACHKALA", 42.98, 47.4),
    ("ANZALI", 37.47, 49.46),
    ("ATYRAU", 47.09, 51.92),
]

API_URL = ("https://api.open-meteo.com/v1/forecast"
           "?latitude={lat}&longitude={lon}"
           "&current=temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,precipitation"
           "&wind_speed_unit=ms&timezone=UTC")

SOURCE = "open-meteo-live"


def _fetch_station(lat: float, lon: float, timeout: int = 15) -> Optional[Dict[str, Any]]:
    """Current weather at one point, or None if there is no usable reading."""
    url = API_URL.format(lat=lat, lon=lon)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        current = payload["current"]
        unit = payload["current_units"]["wind_speed_10m"]
        if unit != "m/s":
            raise ValueError(f"wind speed came in {unit}")
        if current.get("wind_speed_10m") is None or current.get("wind_direction_10m") is None:
            raise ValueError("no wind reading")
    except Exception as exc:
        logger.warning(f"No weather for ({lat},{lon}): {exc}")
        return None
    return {
        "wind_speed_ms": current["wind_speed_10m"],
        "wind_direction_deg": current["wind_direction_10m"],
        "rainfall_mm": current.get("precipitation"),
        "air_temp_c": current.get("temperature_2m"),
        "sea_surface_temp_c": None,
    }


def ingest_weather(db: Optional[CaspianDatabase] = None) -> Dict[str, Any]:
    """Fetches and stores the current weather for all stations.

    A station without a reading is reported in `failed` and stores nothing.
    """
    db = db or CaspianDatabase()
    observed_at = datetime.now(timezone.utc).isoformat()

    # Fetch before taking the database lock, so a slow service cannot freeze the API.
    readings, failed = [], []
    for station, lat, lon in STATIONS:
        values = _fetch_station(lat, lon)
        if values is None:
            failed.append(station)
        else:
            readings.append({
                **values,
                "observed_at": observed_at,
                "coordinates_lat": round(lat, 3),
                "coordinates_lon": round(lon, 3),
                "source": SOURCE,
            })

    with db.locked():
        for reading in readings:
            db.insert_weather(reading)
        db.commit()

    status = "success" if not failed else "partial" if readings else "error"
    logger.info(f"Stored {len(readings)} weather records, {len(failed)} stations failed.")
    return {
        "status": status,
        "stations": len(readings),
        "failed": failed,
        "source": SOURCE,
        "observed_at": observed_at,
    }


if __name__ == "__main__":
    print(ingest_weather())
