"""
Which shores and which places the oil could reach, how likely that is, and when.

A run has arrived at a place when a part of the oil that matters is there, `reached_share` of it.
The chance is the share of the runs that arrived. The first hour is the one by which
`reached_runs` of them arrived, so that a single strange run does not count.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import transform, transform_geom
from scipy import ndimage

from src.area.area import CRS
from src.forecasting.coast import CELL_M, DRY_SEABED, LEFT, TOP, Coast, whole_coast
from src.forecasting.drift import Drift
from src.forecasting.settings import SETTINGS

FILE = Path(__file__).with_name("places.geojson")
AFTER = (24, 48, 72, 168)       # hours
PROTECTED = "protected_area"


@dataclass(frozen=True)
class Reach:
    km_to_coast: float
    hours_to_coast: Optional[float]     # None if the oil does not get there within a week
    hours_to_place: Optional[float]
    in_protected_area: bool             # already at the start
    shore: List[Dict[str, Any]]         # stretches of about 5 km, the likeliest first
    places: List[Dict[str, Any]]


def reach(result: Drift, coast: Optional[Coast] = None, settings: Dict[str, Any] = SETTINGS["reach"]) -> Reach:
    coast = coast or whole_coast()
    runs, particles = result.landed_hour.shape
    enough = max(1, int(np.ceil(settings["reached_share"] * particles)))

    def arrival(hours: np.ndarray) -> Dict[str, Any]:
        """When each particle arrived, by run and particle, becomes the chance and the first hour."""
        arrived = np.sort(np.partition(hours, enough - 1, axis=1)[:, enough - 1])
        first = arrived[int(np.ceil(settings["reached_runs"] * runs)) - 1]
        return {"chance": {after: round(float((arrived <= after).mean()), 2) for after in AFTER},
                "first_hour": float(first) if np.isfinite(first) else None}

    def likely(found: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        kept = [one for one in found if one["chance"][AFTER[-1]] >= settings["smallest_chance"]]
        return sorted(kept, key=lambda one: [-one["chance"][after] for after in reversed(AFTER)])

    # What lay on the shore at the start has landed at hour 0 in each run.
    ashore = (runs, len(result.ashore_x))
    hours = np.hstack([result.landed_hour, np.zeros(ashore)])
    x = np.hstack([result.x[-1], np.broadcast_to(result.ashore_x, ashore)])
    y = np.hstack([result.y[-1], np.broadcast_to(result.ashore_y, ashore)])
    to_coast = arrival(hours)["first_hour"]

    shore = []
    landed = np.isfinite(hours)
    stretch_m = settings["stretch_km"] * 1000
    names = np.stack([y // stretch_m, x // stretch_m], axis=-1)
    for name in np.unique(names[landed], axis=0):
        here = landed & (names == name).all(axis=-1)
        if here.sum() < enough:
            continue
        (longitude,), (latitude,) = transform(CRS, "EPSG:4326", [x[here].mean()], [y[here].mean()])
        shore.append({"latitude": round(latitude, 3), "longitude": round(longitude, 3),
                      "dry_seabed": bool((coast.kind_at(x[here], y[here]) == DRY_SEABED).mean() > 0.5),
                      **arrival(np.where(here, hours, np.inf))})

    reached = [{**{key: place[key] for key in ("id", "name", "kind", "country", "latitude", "longitude")}, **arrival(when)}
               for place, when in zip(places(), result.zone_hours)]
    first_hours = [place["first_hour"] for place in reached if place["first_hour"] is not None]
    return Reach(
        km_to_coast=0.0 if to_coast == 0 else round(float(coast.km_to_land(result.x[0, 0], result.y[0, 0]).min()), 1),
        hours_to_coast=to_coast,
        hours_to_place=min(first_hours, default=None),
        in_protected_area=any(place["kind"] == PROTECTED and place["first_hour"] == 0 for place in reached),
        shore=likely(shore),
        places=likely(reached))


def places() -> List[Dict[str, Any]]:
    """Ports, terminals, platforms, water intakes and protected areas."""
    return [feature["properties"] for feature in _features()]


@lru_cache(maxsize=1)
def zones() -> np.ndarray:
    """For each square of the coast one bit for each place, in the order of `places()`, for `drift()`."""
    result = np.zeros(whole_coast().kinds.shape, np.uint64)
    for number, feature in enumerate(_features()):
        result[squares_near(feature["geometry"], SETTINGS["reach"]["place_km"])] |= np.uint64(1 << number)
    result.setflags(write=False)
    return result


def squares_near(geometry: Dict[str, Any], km: float) -> np.ndarray:
    """The squares of the coast in an area and next to it, or those within `km` of a point."""
    shape = whole_coast().kinds.shape
    geometry = transform_geom("EPSG:4326", CRS, geometry)
    if "Polygon" in geometry["type"]:
        inside = rasterize([geometry], out_shape=shape, transform=from_origin(LEFT, TOP, CELL_M, CELL_M), all_touched=True)
        return ndimage.binary_dilation(inside, np.ones((3, 3)))
    near = np.zeros(shape, bool)
    size = int(np.ceil(km * 1000 / CELL_M)) + 1
    for x, y in [geometry["coordinates"]] if geometry["type"] == "Point" else geometry["coordinates"]:
        row, column = int((TOP - y) // CELL_M), int((x - LEFT) // CELL_M)
        part = near[max(row - size, 0):max(row + size + 1, 0), max(column - size, 0):max(column + size + 1, 0)]
        rows, columns = np.indices(part.shape) + [[[max(row - size, 0)]], [[max(column - size, 0)]]]
        part |= np.hypot(LEFT + (columns + 0.5) * CELL_M - x, TOP - (rows + 0.5) * CELL_M - y) <= km * 1000
    return near


@lru_cache(maxsize=1)
def _features() -> List[Dict[str, Any]]:
    return json.loads(FILE.read_text(encoding="utf-8"))["features"]
