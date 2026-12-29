"""The forecast and the criticality of one oil incident, from the wind to the database."""

from __future__ import annotations

import logging
import zlib
from datetime import datetime, timedelta
from typing import Any, Dict, List

import numpy as np
import rasterio
from rasterio.warp import transform

from src.area.area import CRS
from src.detection.conditions import NoWind
from src.detection.detector import ICE_SHARE
from src.forecasting.criticality import Criticality, criticality
from src.forecasting.drift import FRAMES, HOURS, Area, Drift, NoSeaNearby, drift, possible_area
from src.forecasting.reach import PROTECTED, Reach, reach, zones
from src.forecasting.settings import SETTINGS
from src.forecasting.wind import Wind, wind_for
from src.infrastructure.assets import haversine_km
from src.review import best_pass, piece_ids
from src.storage.db import LOCK_REVIEW, Database

logger = logging.getLogger("Forecast")

LIKELY, POSSIBLE = 0.5, 0.9         # the shares of the runs that the two areas hold
NO_LONGER_LATE = timedelta(days=30)     # wind that is not there after this time will not come
CONFIDENCES = ("high", "medium", "low")
# From which chance after 72 hours on an asset is threatened how much, and when somebody should look at it.
THREATS = ((0.5, "CRITICAL", "IMMEDIATE"), (0.25, "HIGH", "Within 48 hours"), (0.1, "MODERATE", "Within 7 days"),
           (0.0, "LOW", "Routine"))


def make_forecast(db: Database, incident: Dict[str, Any], now: datetime) -> bool:
    """Calculates and stores the forecast of an incident from `db.forecasts_due()`.

    False if there is no newer wind than in the forecast it has. If an answer gives the incident other
    pieces while this runs, the result is thrown away, and the incident stays due.
    """
    name = incident["incident_id"]
    pieces = db.patches_of_incident(name)
    if not pieces:
        return True     # withdrawn a moment ago
    seen = best_pass(pieces)
    start = seen[0]["captured_at"]
    try:
        wind = wind_for(start, HOURS, now)
    except NoWind:
        if now - start < NO_LONGER_LATE:
            raise
        return _store(db, name, pieces, {**_run(pieces, start, now), "problem": "NOAA's archive has no wind for these days."})
    if incident["wind_run"] is not None and wind.newest_run <= incident["wind_run"]:
        return False
    with rasterio.Env():        # one for all the maps that are drawn below. Starting one takes longer than drawing
        return _calculate(db, name, incident, pieces, seen, wind, now)


def _calculate(db: Database, name: str, incident: Dict[str, Any], pieces: List[Dict[str, Any]], seen: List[Dict[str, Any]],
               wind: Wind, now: datetime) -> bool:
    start = seen[0]["captured_at"]
    try:
        result = drift([piece["outline"] for piece in seen], start, wind, seed=zlib.crc32(name.encode()), zones=zones())
    except NoSeaNearby as exc:
        return _store(db, name, pieces, {**_run(pieces, start, now), "problem": str(exc)})
    reached = reach(result)
    size = sum(piece["area_km2"] for piece in seen)
    score = criticality(size, reached.km_to_coast, reached.hours_to_coast, reached.hours_to_place, _confidence(seen))
    run = {**_run(pieces, start, now), "wind_run": wind.newest_run, "wind_source": wind.source, "under_ice": _meets_ice(result, wind),
           "shore": reached.shore, "places": reached.places}
    # At the start the oil is where the satellite saw it, so the outline of the slick is better than one made of particles.
    slick = Area({"type": "MultiPolygon", "coordinates": [part for piece in seen for part in _polygons(piece["outline"])]}, size)
    frames = [_frame(result, hour, *((slick, slick) if hour == 0 else
                                     (possible_area(result, hour, share) for share in (LIKELY, POSSIBLE)))) for hour in FRAMES]
    stored = _store(db, name, pieces, run, frames, _risks(reached, incident, now),
                    _numbers(reached, score))
    logger.info(f"{name}: criticality {score.score} ({score.band}), wind of {wind.newest_run:%d %B %H}:00 UTC.")
    return stored


def _store(db: Database, name: str, pieces: List[Dict[str, Any]], *forecast: Any) -> bool:
    with db.transaction(lock=LOCK_REVIEW):
        if piece_ids(db.patches_of_incident(name)) == piece_ids(pieces):
            db.save_forecast(name, *forecast)
        else:
            logger.info(f"{name} has other pieces now, so its forecast starts from the beginning.")
    return True


def _run(pieces: List[Dict[str, Any]], start: datetime, now: datetime) -> Dict[str, Any]:
    return {"made_at": now, "starts_at": start, "pieces": piece_ids(pieces), "settings": SETTINGS}


def _confidence(pieces: List[Dict[str, Any]]) -> str:
    """How sure the backend is of the surest piece that looks like oil."""
    sure = [piece["type_confidence"] for piece in pieces if piece["likely_type"] == "oil"]
    return min(sure, key=CONFIDENCES.index, default=CONFIDENCES[-1])


def _meets_ice(result: Drift, wind: Wind) -> bool:
    """Whether a part of the oil that matters comes to where ice is."""
    for hour, x, y in zip(result.hours, result.x, result.y):
        ice = wind.ice_at(result.at(hour), x, y)
        if (ice > ICE_SHARE).mean() >= SETTINGS["reach"]["reached_share"]:
            return True
    return False


def _polygons(outline: Dict[str, Any]) -> List[Any]:
    return outline["coordinates"] if outline["type"] == "MultiPolygon" else [outline["coordinates"]]


def _frame(result: Drift, hour: int, likely: Area, possible: Area) -> Dict[str, Any]:
    number = result.hours.index(hour)
    x, y = result.x[number], result.y[number]
    middle_x, middle_y = x.mean(), y.mean()
    (longitude,), (latitude,) = transform(CRS, "EPSG:4326", [middle_x], [middle_y])
    landed = float(result.landed_by(hour).mean())
    return {
        "hours": hour,
        "forecast_day": hour / 24,
        "horizon_week": 1,
        "centroid_lat": round(latitude, 4),
        "centroid_lon": round(longitude, 4),
        "dispersion_radius_km": round(float(np.quantile(np.hypot(x - middle_x, y - middle_y), POSSIBLE)) / 1000, 2),
        "spread_area_km2": round(possible.km2, 2),
        "active_fraction": round(1 - landed, 3),
        "beached_fraction": round(landed, 3),
        "likely_area": likely.outline,
        "possible_area": possible.outline,
    }


def _risks(reached: Reach, incident: Dict[str, Any], now: datetime) -> List[Dict[str, Any]]:
    """The assets that the oil could reach within the 72 hours of the criticality."""
    risks = []
    for place in reached.places:
        chance = place["chance"][SETTINGS["criticality"]["full_hours"]]
        if place["kind"] == PROTECTED or chance < SETTINGS["reach"]["smallest_chance"]:
            continue
        _, threat, look = next(level for level in THREATS if chance >= level[0])
        distance = haversine_km(incident["coordinates_lat"], incident["coordinates_lon"], place["latitude"], place["longitude"])
        risks.append({
            "asset_id": place["id"], "distance_km": round(distance, 2), "risk_score": round(chance * 100, 1),
            "arrival_days": None if place["first_hour"] is None else round(place["first_hour"] / 24, 2),
            "threat_level": threat, "inspection_priority": look, "computed_at": now})
    return risks


def _numbers(reached: Reach, score: Criticality) -> Dict[str, Any]:
    return {
        "priority_score": score.score,
        "urgency_classification": score.band,
        "coastline_distance_m": round(reached.km_to_coast * 1000),
        "in_protected_ecosystem_zone": int(reached.in_protected_area),
        "priority_factors": {**score.factors, "raised_by_size": score.raised_by_size,
                             "hours_to_coast": reached.hours_to_coast, "hours_to_place": reached.hours_to_place},
    }
