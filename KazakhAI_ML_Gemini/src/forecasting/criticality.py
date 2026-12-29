"""How urgent an oil slick is, from 0 to 100: the average of five numbers that each go from 0 to 100."""

from __future__ import annotations

from dataclasses import dataclass
from math import sqrt
from typing import Any, Dict, Optional

from src.forecasting.settings import SETTINGS


@dataclass(frozen=True)
class Criticality:
    score: float
    band: str                       # critical, high, moderate or low
    factors: Dict[str, float]
    raised_by_size: bool            # a large slick is at least high, whatever the average says


def criticality(size_km2: float, km_to_coast: float, hours_to_coast: Optional[float], hours_to_place: Optional[float],
                confidence: Optional[str], settings: Dict[str, Any] = SETTINGS["criticality"]) -> Criticality:
    """No hours means that the oil does not get there. An unknown confidence counts as low."""

    def soon(hours: Optional[float]) -> float:
        return 0 if hours is None else 100 * (1 - hours / settings["full_hours"])

    sure = settings["confidence"]
    factors = {
        "size": 100 * sqrt(size_km2 / settings["full_size_km2"]),
        "distance": 100 * (1 - km_to_coast / settings["full_distance_km"]),
        "coast_time": soon(hours_to_coast),
        "place_time": soon(hours_to_place),
        "confidence": sure.get(confidence, sure["low"]),
    }
    factors = {name: round(min(100, max(0, value)), 1) for name, value in factors.items()}
    weights = settings["weights"]
    average = sum(factors[name] * weights[name] for name in factors) / sum(weights.values())
    raised = size_km2 >= settings["always_high_km2"] and average < settings["bands"]["high"]
    score = round(settings["bands"]["high"] if raised else average, 1)
    return Criticality(float(score), _band(score, settings["bands"]), factors, raised)


def _band(score: float, bands: Dict[str, float]) -> str:
    return next((name for name, least in sorted(bands.items(), key=lambda one: -one[1]) if score >= least), "low")
