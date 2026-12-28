"""
Looks for possible slicks in one stored image, and says how far the answer can be trusted.

An image without a dark patch is only "nothing found" if enough of its sea could be judged.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from dataclasses import dataclass, field
from typing import Any, Dict, List

import rasterio
from rasterio.errors import RasterioError
from rasterio.warp import transform, transform_geom

from src.area.area import CRS, GRID_M, near_shore
from src.detection.conditions import conditions_at
from src.detection.detector import DETECTOR, STEP_M, Patch, brightness_of, find_patches
from src.images import files

LEAST_CHECKABLE = 0.5       # of the watched sea in the image's outline, to say that nothing was found
GDAL_CACHE_MB = 32          # it would take 5% of the server's memory


class CheckError(RuntimeError):
    """The image could not be looked through. The message is safe to show and to log."""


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
    checkable_share: float      # of the watched sea in the image's outline
    left_out: Dict[str, float]  # the rest of it, by reason
    wind_low_ms: float
    wind_high_ms: float
    weather_source: str
    detector: str
    patches: List[PossibleSlick] = field(default_factory=list)


def check_image(image: Dict[str, Any]) -> CheckResult:
    """Looks through a stored image, given as its row in the database.

    Raises CheckError, FileError, or ConditionsError, which is WeatherNotReady if a later
    try may work.
    """
    conditions = conditions_at(image["captured_at"])
    vv, bounds, place = _read(image)
    brightness, sea = brightness_of(vv)
    del vv                          # 90 MB in the largest images
    wind_ms, ice_share = conditions.on_grid(bounds, STEP_M)
    found = find_patches(brightness, sea, near_shore(bounds, STEP_M), wind_ms, ice_share, place)

    # The detector counts the sea that has data. Where data is missing, nobody can judge either.
    with_data = image["valid_share"]
    checkable = round(with_data * found.checkable_share, 3)
    left_out = {reason: round(with_data * share, 3) for reason, share in found.left_out.items()}
    if found.patches:
        result = "possible_slicks"
    else:
        result = "nothing_found" if checkable >= LEAST_CHECKABLE else "not_reliable"
    return CheckResult(
        result=result, checkable_share=checkable, left_out={**left_out, "no_data": round(1 - with_data, 3)},
        wind_low_ms=round(found.wind_low_ms, 1), wind_high_ms=round(found.wind_high_ms, 1),
        weather_source=conditions.source, detector=DETECTOR, patches=[_on_the_map(patch) for patch in found.patches])


def _read(image: Dict[str, Any]) -> Any:
    """The VV channel of the stored file, its bounds and its place on the map."""
    with tempfile.NamedTemporaryFile(prefix="check-", suffix=".tif") as copy:
        with files.open_file(image["file_key"]) as source:
            shutil.copyfileobj(source, copy)
        copy.seek(0)
        if hashlib.file_digest(copy, "sha256").hexdigest() != image["file_sha256"]:
            raise CheckError("The stored file has changed since it was downloaded.")
        try:
            with rasterio.Env(GDAL_CACHEMAX=GDAL_CACHE_MB), rasterio.open(copy.name) as file:
                if file.crs != CRS or file.res != (GRID_M, GRID_M) or file.dtypes[0] != "uint16":
                    raise CheckError(f"The stored file is not on the grid of {GRID_M} m.")
                return file.read(1), tuple(file.bounds), file.transform
        except RasterioError:
            raise CheckError("The stored file cannot be read as a radar image.") from None


def _on_the_map(patch: Patch) -> PossibleSlick:
    (lon,), (lat,) = transform(CRS, "EPSG:4326", [patch.centre[0]], [patch.centre[1]])
    return PossibleSlick(
        outline=transform_geom(CRS, "EPSG:4326", patch.outline, precision=5),
        centre_lat=round(lat, 5), centre_lon=round(lon, 5), area_km2=round(patch.area_km2, 2),
        length_km=round(patch.length_km, 1), contrast_db=round(patch.contrast_db, 1),
        wind_ms=round(patch.wind_ms, 1), score=patch.score)
