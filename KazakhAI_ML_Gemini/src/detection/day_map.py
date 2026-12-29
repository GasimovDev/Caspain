"""
The daily map of the whole watched sea: fetches it, looks for places with unusual algae or mud,
and keeps the values as a small file. From that file any find can later get the values at its place.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import transform, transform_geom
from rasterio.windows import Window

from src.area.area import CRS
from src.area.outlines import inside
from src.detection.check import LEAST_CHECKABLE, CheckResult, PossibleSlick
from src.detection.colour_map import DETECTOR, LEAST_TIMES, MapResult, find_unusual, near_shore, normal_of, watched_sea
from src.detection.kind import ALGAE, MUD, MapView, likely_type
from src.detection.picture import draw_values
from src.images.ocean_colour import KELVIN, DayMap, MapError, fetch_colour, fetch_heat
from src.images.radar import RadarError

logger = logging.getLogger("Maps")

# The layers of the file. All are whole numbers, and 0 means that nothing is known.
CHLOROPHYLL, SILT, WARMTH, CLASS = 1, 2, 3, 4       # (log10 + 4) x 5000 twice, kelvin x 100, and:
NORMAL = 1                                          # seen, and nothing unusual
CLASSES = {ALGAE: 2, MUD: 3}


@dataclass(frozen=True)
class DayRead:
    found: CheckResult
    captured_at: datetime           # the first pass of the satellite
    units_spent: float


def check_day(day: date, target: Path) -> DayRead:
    """Fetches the map of a day and looks through it. Raises RadarError if Copernicus does not give it."""
    colour = fetch_colour(day)
    units = colour.units_spent
    if colour.captured_at is None:
        raise MapError(f"Copernicus has no map of {day} yet.", units)
    normal = normal_of(day.month)
    result = find_unusual(colour, normal, watched_sea())
    warmth = None
    if result.seen_share > 0:
        try:
            warmth, spent = fetch_heat(day)
            units += spent
        except RadarError as exc:           # the temperature only helps to explain a find
            units += exc.units_spent
            logger.warning(f"The map of {day} has no temperature: {exc}")
    _save(colour, warmth, result, target)
    away = 1 - near_shore()
    share, no_normal = round(result.seen_share * away, 3), round(result.no_normal * away, 3)
    left_out = {"shore": round(1 - away, 3), "no_normal": no_normal, "clouds": round(away - share - no_normal, 3)}
    with rasterio.open(target) as file:
        finds = _on_the_map(file, colour, result)
    return DayRead(CheckResult(
        result="possible_slicks" if finds else "nothing_found" if share >= LEAST_CHECKABLE else "not_reliable",
        checkable_share=share, left_out=left_out, wind_low_ms=None, wind_high_ms=None,
        weather_source=None, detector=DETECTOR, patches=finds), colour.captured_at, units)


def _save(colour: DayMap, warmth: Optional[np.ndarray], result: MapResult, target: Path) -> None:
    classes = result.seen.astype(np.uint16) * NORMAL
    for kind, where in result.unusual.items():
        classes[where] = CLASSES[kind]
    layers = [np.where(result.seen, np.nan_to_num((values + 4) * 5000), 0) for values in (colour.chlorophyll, colour.mud)]
    if warmth is None:
        layers.append(np.zeros(classes.shape))
    else:
        by = classes.shape[0] // warmth.shape[0]
        layers.append(np.where(result.seen, np.nan_to_num((warmth + KELVIN) * 100).repeat(by, axis=0).repeat(by, axis=1), 0))
    with rasterio.open(target, "w", driver="GTiff", width=classes.shape[1], height=classes.shape[0], count=4, dtype="uint16",
                       crs=CRS, transform=from_origin(colour.bounds[0], colour.bounds[3], colour.step_m, colour.step_m),
                       nodata=0, compress="deflate", predictor=2, tiled=True, blockxsize=256, blockysize=256) as file:
        file.update_tags(DAY=str(colour.day), DETECTOR=DETECTOR, CREDIT="Contains modified Copernicus Sentinel data",
                         LAYERS="(log10 of chlorophyll in mg/m3 + 4) x 5000, (log10 of mud in g/m3 + 4) x 5000, "
                                "kelvin x 100, 1 normal 2 algae 3 muddy water")
        for number, layer in enumerate((*layers, classes), 1):
            file.write(np.clip(np.round(layer), 0, 65535).astype(np.uint16), number)


def _on_the_map(file: rasterio.DatasetReader, colour: DayMap, result: MapResult) -> List[PossibleSlick]:
    finds = []
    for find in result.finds:
        (lon,), (lat,) = transform(CRS, "EPSG:4326", [find.centre[0]], [find.centre[1]])
        kind = likely_type("map", None, view(file, colour.captured_at, *inside(file, find.outline)))
        values = colour.chlorophyll if find.kind == ALGAE else colour.mud
        others = [other.outline for other in result.finds if other is not find]
        finds.append(PossibleSlick(
            outline=transform_geom(CRS, "EPSG:4326", find.outline, precision=5), centre_lat=round(lat, 5), centre_lon=round(lon, 5),
            area_km2=round(find.area_km2, 2), length_km=round(find.length_km, 1), contrast_db=None, wind_ms=None,
            score=min(100, round(50 * find.times_normal / LEAST_TIMES)),
            picture=draw_values(np.where(result.seen, values, np.nan), colour.bounds, find.outline, others),
            likely_type=kind.type, type_confidence=kind.confidence, type_reasons=kind.reasons))
    return finds


def view(file: rasterio.DatasetReader, captured_at: datetime, pixels: np.ndarray, window: Window) -> MapView:
    """What a stored map shows at a place: `pixels` is True for those of `window` that belong to it."""
    chlorophyll, mud, warmth, classes = file.read(window=window, boundless=True, fill_value=0)[:, pixels]
    seen = classes > 0
    if not seen.any():
        return MapView(captured_at, 0.0, {}, None, None, None, None, None)
    normal = normal_of(captured_at.month)
    by = file.height // normal.mud.shape[0]
    rows, columns = ((index[seen] + first) // by for index, first in zip(np.nonzero(pixels), (window.row_off, window.col_off)))
    values = []
    for stored, usual in ((chlorophyll, normal.chlorophyll), (mud, normal.mud)):
        level = stored[seen] / 5000 - 4
        values += [float(10 ** np.median(level)), float(10 ** np.median(level - usual[rows, columns]))]
    known = warmth[seen & (warmth > 0)]
    return MapView(captured_at, float(seen.mean()), {kind: float((classes[seen] == number).mean()) for kind, number in CLASSES.items()},
                   *values, float(np.median(known)) / 100 - KELVIN if known.size else None)
