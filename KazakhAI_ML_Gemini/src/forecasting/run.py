"""The forecast and the criticality of one oil incident, from the wind to the database."""

from __future__ import annotations

import logging
import zlib
from datetime import datetime
from typing import Any, Dict, List

import numpy as np
import rasterio
from rasterio.warp import transform

from src.area.area import CRS
from src.detection.detector import ICE_SHARE
from src.forecasting.criticality import Criticality, criticality
from src.forecasting.drift import FRAMES, HOURS, Drift, NoSeaNearby, drift, possible_area
from src.forecasting.reach import PROTECTED, Reach, reach, zones
from src.forecasting.settings import SETTINGS
from src.forecasting.wind import Wind, wind_for
from src.infrastructure.assets import haversine_km
from src.review import best_pass
from src.storage.db import LOCK_REVIEW, Database

logger = logging.getLogger("Forecast")

LIKELY, POSSIBLE = 0.5, 0.9         # the shares of the runs that the two areas hold
CONFIDENCES = ("high", "medium", "low")
# From which chance after 72 hours on an asset is threatened how much, and when somebody should look at it.
THREATS = ((0.5, "CRITICAL", "IMMEDIATE"), (0.25, "HIGH", "Within 48 hours"), (0.1, "MODERATE", "Within 7 days"),
           (0.0, "LOW", "Routine"))


def make_forecast(db: Database, incident: Dict[str, Any], now: datetime) -> bool:
    """Calculates and stores the forecast of an incident from `db.forecasts_due()`.

    False if there is no newer wind than in the forecast it has. If somebody answers about a piece
    while this runs, the result is thrown away, and the incident stays due.
    """
    name = incident["incident_id"]
    pieces = db.patches_of_incident(name)
    if not pieces:
        return True     # withdrawn a moment ago
    seen = best_pass(pieces)
    wind = wind_for(seen[0]["captured_at"], HOURS, now)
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
        return _store(db, name, pieces, {**_run(start, now), "problem": str(exc)})
    reached = reach(result)
    size = sum(piece["area_km2"] for piece in seen)
    score = criticality(size, reached.km_to_coast, reached.hours_to_coast, reached.hours_to_place, _confidence(seen))
    run = {**_run(start, now), "wind_run": wind.newest_run, "wind_source": wind.source, "under_ice": _meets_ice(result, wind),
           "shore": reached.shore, "places": reached.places}
    stored = _store(db, name, pieces, run, [_frame(result, hour) for hour in FRAMES], _risks(reached, incident, now),
                    _numbers(reached, score))
    logger.info(f"{name}: criticality {score.score} ({score.band}), wind of {wind.newest_run:%d %B %H}:00 UTC.")
    return stored


def _store(db: Database, name: str, pieces: List[Dict[str, Any]], *forecast: Any) -> bool:
    def answers(some: List[Dict[str, Any]]) -> List[Any]:
        return sorted((piece["patch_id"], piece["review_id"]) for piece in some)

    with db.transaction(lock=LOCK_REVIEW):
        if answers(db.patches_of_incident(name)) == answers(pieces):
            db.save_forecast(name, *forecast)
        else:
            logger.info(f"{name} was judged again, so its forecast starts from the beginning.")
    return True


def _run(start: datetime, now: datetime) -> Dict[str, Any]:
    return {"made_at": now, "starts_at": start, "settings": SETTINGS}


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


def _frame(result: Drift, hour: int) -> Dict[str, Any]:
    number = result.hours.index(hour)
    x, y = result.x[number], result.y[number]
    middle_x, middle_y = x.mean(), y.mean()
    (longitude,), (latitude,) = transform(CRS, "EPSG:4326", [middle_x], [middle_y])
    possible = possible_area(result, hour, POSSIBLE)
    landed = float(result.landed_by(hour).mean())
    return {
        "hours": hour,
        "forecast_day": hour / 24,
        "horizon_week": 1,
        "centroid_lat": round(latitude, 4),
        "centroid_lon": round(longitude, 4),
        "dispersion_radius_km": round(float(np.quantile(np.hypot(x - middle_x, y - middle_y), POSSIBLE)) / 1000, 2),
        "spread_area_km2": possible.km2,
        "active_fraction": round(1 - landed, 3),
        "beached_fraction": round(landed, 3),
        "likely_area": possible_area(result, hour, LIKELY).outline,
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
