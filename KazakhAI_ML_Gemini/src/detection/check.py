"""Looks for possible slicks in one stored image."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass(frozen=True)
class PossibleSlick:
    outline: Dict[str, Any]     # GeoJSON, longitude and latitude
    centre_lat: float
    centre_lon: float
    area_km2: float
    length_km: float
    contrast_db: float
    wind_ms: float
    score: int


@dataclass(frozen=True)
class CheckResult:
    result: str                 # possible_slicks, nothing_found or not_reliable
    checkable_share: float
    left_out: Dict[str, float]
    wind_low_ms: float
    wind_high_ms: float
    weather_source: str
    detector: str
    patches: List[PossibleSlick] = field(default_factory=list)
