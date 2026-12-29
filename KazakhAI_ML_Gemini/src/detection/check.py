"""
Looks for possible slicks in one stored image, and says how far the answer can be trusted.

An image without a dark patch is only "nothing found" if enough of its sea could be judged.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional

import numpy as np
import rasterio
from rasterio.errors import RasterioError
from rasterio.warp import transform, transform_geom

from src.area.area import CRS, GRID_M, READ_CACHE, near_shore
from src.detection.conditions import conditions_at
from src.detection.detector import CALM_DB, DETECTOR, STEP_M, Patch, brightness_of, find_patches, halve, was_tested_on
from src.detection.kind import UNKNOWN, likely_type
from src.detection.network import Network, load, run
from src.detection.picture import draw
from src.images import files

logger = logging.getLogger("Check")

LEAST_CHECKABLE = 0.5       # of the watched sea in the image's outline, to say that nothing was found
MOST_OF_BOTH = 0.95         # of the sea must be in both bands of an image for the network


class CheckError(RuntimeError):
    """The image could not be looked through. The message is safe to show and to log."""


@dataclass(frozen=True)
class PossibleSlick:
    outline: Dict[str, Any]     # GeoJSON, longitude and latitude
    centre_lat: float
    centre_lon: float
    area_km2: float
    length_km: float
    contrast_db: Optional[float]    # only radar measures it
    wind_ms: Optional[float]        # only looked up for radar
    score: int
    picture: bytes              # a PNG for the person who judges it
    likely_type: str = UNKNOWN
    type_confidence: Optional[str] = None
    type_reasons: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class CheckResult:
    result: str                 # possible_slicks, nothing_found or not_reliable
    checkable_share: float      # of the watched sea in the image's outline
    left_out: Dict[str, float]  # the rest of it, by reason
    wind_low_ms: Optional[float]
    wind_high_ms: Optional[float]
    weather_source: Optional[str]
    detector: str
    patches: List[PossibleSlick] = field(default_factory=list)


def check_image(image: Dict[str, Any]) -> CheckResult:
    """Looks through a stored image, given as its row in the database.

    Raises CheckError, FileError, or ConditionsError, which is WeatherNotReady if a later
    try may work.
    """
    conditions = conditions_at(image["captured_at"])
    with _opened(image) as file:
        bounds = tuple(file.bounds)
        network = load("radar") if was_tested_on(image["platform"]) and file.count == 2 else None
        chance = _look(file, network) if network else None
        brightness, sea = brightness_of(file.read(1))
        wind_ms, ice_share = conditions.on_grid(bounds, STEP_M)
        # Below this brightness the satellite sees no waves. Of others we know it only if their owner says it.
        calm_db = CALM_DB if was_tested_on(image["platform"]) else image["noise_db"]
        found = find_patches(brightness, sea, near_shore(bounds, STEP_M), wind_ms, ice_share, file.transform, calm_db,
                             *() if chance is None else (chance, float(network.notes["oil_from"])))
        del brightness, sea, wind_ms, ice_share
        patches = _on_the_map(file, found.patches)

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
        weather_source=conditions.source, detector=DETECTOR if chance is None else network.name, patches=patches)


def _look(file: rasterio.DatasetReader, network: Network) -> Optional[np.ndarray]:
    """How likely the network takes each point of 80 m for oil. None if the second band is missing in much of the image,
    because the network has only learned from images with both."""
    db, seen = None, None
    for band in (1, 2):
        power, known = halve(file.read(band))
        if db is None:
            db, seen = np.empty((2, *power.shape), np.float32), known
        elif (known & seen).sum() < MOST_OF_BOTH * seen.sum():
            return None
        db[band - 1] = 10 * np.log10(np.maximum(power, 1e-6))
        db[band - 1][~known] = np.median(db[band - 1][known]) if known.any() else -22
        seen &= known
    try:
        return np.nan_to_num(run(network, db, seen)[0], copy=False)
    except Exception:       # the rules can look through every image that the network can
        logger.exception("The network for radar images failed, so the rules look for slicks.")
        return None


@contextmanager
def _opened(image: Dict[str, Any]) -> Iterator[rasterio.DatasetReader]:
    """The stored file as a radar image. It is only used if nothing has changed in it."""
    with tempfile.NamedTemporaryFile(prefix="check-", suffix=".tif") as copy:
        with files.open_file(image["file_key"]) as source:
            shutil.copyfileobj(source, copy)
        copy.seek(0)
        if hashlib.file_digest(copy, "sha256").hexdigest() != image["file_sha256"]:
            raise CheckError("The stored file has changed since it was downloaded.")
        try:
            with rasterio.Env(GDAL_CACHEMAX=READ_CACHE), rasterio.open(copy.name) as file:
                if file.crs != CRS or file.res != (GRID_M, GRID_M) or file.dtypes[0] != "uint16":
                    raise CheckError(f"The stored file is not on the grid of {GRID_M} m.")
                yield file
        except RasterioError:
            raise CheckError("The stored file cannot be read as a radar image.") from None


def _on_the_map(file: rasterio.DatasetReader, patches: List[Patch]) -> List[PossibleSlick]:
    """The patches in longitude and latitude, each with its picture."""
    outlines = [transform_geom(CRS, "EPSG:4326", patch.outline, precision=5) for patch in patches]
    slicks, kind = [], likely_type("radar")     # photos and maps of the same day are looked up later
    for number, (patch, outline) in enumerate(zip(patches, outlines)):
        (lon,), (lat,) = transform(CRS, "EPSG:4326", [patch.centre[0]], [patch.centre[1]])
        slicks.append(PossibleSlick(
            outline=outline, centre_lat=round(lat, 5), centre_lon=round(lon, 5), area_km2=round(patch.area_km2, 2),
            length_km=round(patch.length_km, 1), contrast_db=round(patch.contrast_db, 1),
            wind_ms=round(patch.wind_ms, 1), score=patch.score,
            picture=draw(file, outline, outlines[:number] + outlines[number + 1:]),
            likely_type=kind.type, type_confidence=kind.confidence, type_reasons=kind.reasons))
    return slicks
