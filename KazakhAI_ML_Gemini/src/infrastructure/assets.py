"""
The ports, terminals, platforms and water intakes on the Caspian.

They come from the list of places of the forecast, which tools/build_places.py makes from
OpenStreetMap and from radar images.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List

from src.forecasting.reach import PROTECTED, places

SUBCATEGORIES = {"platform": "offshore_field", "terminal": "oil_terminal", "port": "cargo_port", "water_intake": "sea_water_intake"}


def build_asset_catalog() -> List[Dict[str, Any]]:
    return [{
        "asset_id": place["id"],
        "name": place["name"],
        "category": place["kind"],
        "subcategory": SUBCATEGORIES[place["kind"]],
        "country": place["country"],
        "coordinates_lat": place["latitude"],
        "coordinates_lon": place["longitude"],
        "replacement_value_usd": None,  # no sourced figure yet
        "description": f"{place['name']} ({place['country']})",
        "source": place["source"],
    } for place in places() if place["kind"] != PROTECTED]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Computes great-circle distance in kilometres (standard-library only)."""
    r = 6371.0088
    lat1_r = math.radians(lat1)
    lat2_r = math.radians(lat2)
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = math.sin(d_lat / 2) ** 2 + math.cos(lat1_r) * math.cos(lat2_r) * math.sin(d_lon / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))
