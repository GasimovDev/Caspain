"""
Daily maps of the watched sea: chlorophyll, mud and water temperature, measured by Sentinel-3.

They come from the same Copernicus service as the radar images, and share its monthly quota.
A map covers the whole watched sea with one request. Under clouds there is nothing.

Chlorophyll shows algae. Mud is all matter that floats in the water ("total suspended matter").
Both are worked out by the neural network of the European Space Agency for coastal water. It also
gives values for thin clouds and haze, and these are far too high. So a map also has the light
itself in four colours, which shows whether a value can be right.
"""

from __future__ import annotations

import io
import json
import tarfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.errors import RasterioError
from rasterio.io import MemoryFile
from rasterio.warp import transform_geom

from src.area.area import CRS, FOLDER, GRID_M, Bounds, sea_mask
from src.images.catalogue import CatalogueImage
from src.images.radar import Copernicus, RadarError, crs_address

STEP_M = 500
HEAT_STEP_M = 1000              # the sensor for heat sees no finer
NORMAL_STEP_M = 2500            # of the maps of what is normal. The service gives no more than 3000
BOX_M = 5000                    # the box around the sea is a multiple of this, so that all three fit into it
KELVIN = 273.15
PASS_HOUR = 7                   # UTC. Sentinel-3 passes the Caspian between about 6:20 and 7:40,
READY_HOUR = 12                 # and the images are published about two hours later

# Runs at Copernicus for every pixel. A value of 0 means that nothing was seen, because of clouds, land,
# strong glare, or no pass. Chlorophyll (mg/m3) and mud (g/m3) come as their logarithm to base 10.
COLOUR_SCRIPT = """//VERSION=3
function setup() {
  return {input: ["CHL_NN", "TSM_NN", "B08", "B11", "B12", "B17", "dataMask"],
          output: {id: "default", bands: 6, sampleType: "UINT16"}};
}
function level(value) { return Math.min(65535, Math.max(1, Math.round((value + 4) * 5000))); }
function light(value) { return Math.min(65535, Math.max(1, Math.round((value + 0.1) * 50000))); }
function evaluatePixel(s) {
  if (s.dataMask !== 1 || !isFinite(s.CHL_NN) || !isFinite(s.TSM_NN)) return [0, 0, 0, 0, 0, 0];
  return [level(s.CHL_NN), level(s.TSM_NN), light(s.B08), light(s.B11), light(s.B12), light(s.B17)];
}
function updateOutputMetadata(scenes, inputMetadata, outputMetadata) {
  outputMetadata.userData = {times: scenes.tiles.map(tile => tile.date)};
}
"""
# Two bands of heat radiation. The air dims them differently, so that both together give the temperature of the water.
HEAT_SCRIPT = """//VERSION=3
function setup() {
  return {input: ["S8", "S9", "dataMask"], output: {id: "default", bands: 2, sampleType: "UINT16"}};
}
function evaluatePixel(s) { return s.dataMask === 1 && s.S9 > 0 ? [Math.round(s.S8 * 100), Math.round(s.S9 * 100)] : [0, 0]; }
"""


class MapError(RadarError):
    """A map could not be read. The message is safe to log."""


@dataclass(frozen=True)
class DayMap:
    """What Sentinel-3 saw on one day. NaN where it saw nothing. The first row is the north."""

    day: date
    captured_at: Optional[datetime]     # the first pass. None if there was none, or if it is not there yet
    chlorophyll: np.ndarray             # log10 of mg/m3
    mud: np.ndarray                     # log10 of g/m3
    light: np.ndarray                   # reflectance at 665, 709, 754 and 865 nm: red to near-infrared
    bounds: Bounds
    step_m: int
    units_spent: float


@lru_cache(maxsize=1)
def map_bounds() -> Bounds:
    """A box around all watched sea, on a grid of 5 km."""
    with rasterio.open(FOLDER / "sea_mask.tif") as file:
        by = BOX_M // int(file.res[0])
        shape = -(-file.height // by), -(-file.width // by)
        seen = file.read(1, out_shape=shape, window=((0, shape[0] * by), (0, shape[1] * by)), boundless=True,
                         resampling=Resampling.nearest) > 0
        left, top = file.bounds.left, file.bounds.top
    rows, columns = np.flatnonzero(seen.any(axis=1)), np.flatnonzero(seen.any(axis=0))
    return tuple(float(side) for side in (left + (columns[0] - 1) * BOX_M, top - (rows[-1] + 2) * BOX_M,
            left + (columns[-1] + 2) * BOX_M, top - (rows[0] - 1) * BOX_M))


def list_days(start: datetime, end: datetime, now: datetime) -> List[CatalogueImage]:
    """The maps of the days in a period, as far as they can be there already."""
    left, bottom, right, top = map_bounds()
    ring = [(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]
    footprint = transform_geom(CRS, "EPSG:4326", {"type": "Polygon", "coordinates": [ring]}, precision=5)
    first = start.astimezone(timezone.utc).replace(hour=PASS_HOUR, minute=0, second=0, microsecond=0)
    moments = [first + timedelta(days=number) for number in range((end - start).days + 2)]
    return [CatalogueImage(
        image_id=f"S3-{moment:%Y-%m-%d}", platform="sentinel-3", captured_at=moment, capture_ended_at=moment, published_at=None,
        orbit_direction="descending", relative_orbit=None, footprint=footprint, sea_area_km2=_watched_km2())
        for moment in moments if start <= moment < end and now >= moment.replace(hour=READY_HOUR)]


@lru_cache(maxsize=1)
def _watched_km2() -> float:
    return round(float(sea_mask(map_bounds()).sum()) * GRID_M ** 2 / 1e6, 1)


def _ask(service: Copernicus, kind: str, script: str, layers: int, day: date, bounds: Bounds, step_m: int,
         more: Dict[str, Any]) -> Tuple[np.ndarray, List[str]]:
    width, height = round((bounds[2] - bounds[0]) / step_m), round((bounds[3] - bounds[1]) / step_m)
    asked = {
        "input": {"bounds": {"bbox": list(bounds), "properties": {"crs": crs_address(CRS)}},
                  "data": [{"type": kind, "dataFilter": {
                      "timeRange": {"from": f"{day}T00:00:00Z", "to": f"{day}T23:59:59Z"}, **more}}]},
        "output": {"width": width, "height": height,
                   "responses": [{"identifier": "default", "format": {"type": "image/tiff"}},
                                 {"identifier": "userdata", "format": {"type": "application/json"}}]},
        "evalscript": script}
    content = service.process(asked)
    try:
        with tarfile.open(fileobj=io.BytesIO(content)) as tar:
            tiff = tar.extractfile("default.tif").read()
            told = json.loads(tar.extractfile("userdata.json").read() or b"null") or {}
        with MemoryFile(tiff) as memory, memory.open(driver="GTiff") as file:
            pixels = file.read()
    except (tarfile.TarError, KeyError, TypeError, ValueError, RasterioError) as exc:
        raise MapError(f"The map from Copernicus could not be read: {type(exc).__name__}", service.units_spent) from None
    if pixels.shape != (layers, height, width) or pixels.dtype != np.uint16:
        raise MapError("The map from Copernicus could not be read: unexpected size or type", service.units_spent)
    return pixels, [str(when) for when in told.get("times", [])]


def fetch_colour(day: date, step_m: int = STEP_M, session: Any = None) -> DayMap:
    """Chlorophyll and mud on one day (UTC). Raises MapError or RadarError."""
    service, bounds = Copernicus(session or requests.Session()), map_bounds()
    pixels, times = _ask(service, "sentinel-3-olci-l2", COLOUR_SCRIPT, 6, day, bounds, step_m, {})
    values = np.where(pixels[:2] > 0, pixels[:2] / np.float32(5000) - 4, np.nan).astype(np.float32)
    light = np.where(pixels[2:] > 0, pixels[2:] / np.float32(50000) - np.float32(0.1), np.nan).astype(np.float32)
    first = min((_moment(text) for text in times), default=None)
    return DayMap(day, first, values[0], values[1], light, bounds, step_m, service.units_spent)


def fetch_heat(day: date, session: Any = None) -> Tuple[np.ndarray, float]:
    """The temperature of the water in degrees Celsius at about 10 in the morning, and the units it cost.

    It also has values on top of clouds, which are cold. Only use it where the colour map of the day saw the water.
    """
    service = Copernicus(session or requests.Session())
    pixels, _ = _ask(service, "sentinel-3-slstr", HEAT_SCRIPT, 2, day, map_bounds(), HEAT_STEP_M,
                     {"orbitDirection": "DESCENDING"})
    near, far = pixels / np.float32(100)
    # The usual "split window": the more the two bands differ, the more the air has dimmed them.
    warmth = near + 1.0 + 1.5 * (near - far) - KELVIN
    return np.where(pixels[1] > 0, warmth, np.nan).astype(np.float32), service.units_spent


def _moment(text: str) -> datetime:
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)

