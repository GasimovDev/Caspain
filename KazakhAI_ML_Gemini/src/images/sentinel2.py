"""
Colour photos of Sentinel-2, from Google's free public archive. No login is needed.

The archive holds the images as they are taken from space (level 1C). The air scatters blue
light on the way, so `read_photo` takes that part out. What stays is the light that comes from
the sea and its surface. The networks learned from photos treated in a similar way (ACOLITE's
"rhorc"), so a change here means that they must be trained again.
"""

from __future__ import annotations

import logging
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.windows import from_bounds
from rasterio.warp import transform_geom
from scipy import ndimage

from src.area.area import CRS, GRID_M, READ_CACHE, sea_mask
from src.images.catalogue import CatalogueImage

logger = logging.getLogger("Photos")

LIST_URL = "https://storage.googleapis.com/storage/v1/b/gcp-public-data-sentinel-2/o"
FILE_URL = "https://storage.googleapis.com/gcp-public-data-sentinel-2/"
TRIES = 4
TIMEOUT = (10, 60)
AT_ONCE = 4                     # files on their way at the same time

BANDS = ("B01", "B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B11", "B12")
# How much of the light the air scatters straight up and down (Rayleigh optical thickness),
# and how much of it ozone takes away, for each band.
SCATTERED = (0.236, 0.155, 0.0900, 0.0449, 0.0355, 0.0288, 0.0236, 0.0184, 0.0155, 0.0013, 0.0004)
OZONE = (0.001, 0.006, 0.031, 0.018, 0.006, 0.003, 0.002, 0.001, 0.0, 0.0, 0.0)
WATER = 1.34                    # refractive index
SQUARE_M = 100_000
HIGH_CLOUDS = "B10"             # this band sees only high clouds, because the damp air below them swallows its light
HIGH_CLOUD = 0.001              # so much above the background. Oil films stay under 0.0005, thin clouds have 0.001 to 0.006
CLOUD_MARGIN_M = 200            # the edge of a cloud is thin and its mask is rough

NAME = re.compile(r"(S2[A-Z])_MSIL1C_(\d{8}T\d{6})_N(\d{4})_R(\d{3})_T(\d{2}[A-Z]{3})_(\d{8}T\d{6})")
Bounds = Tuple[float, float, float, float]  # left, bottom, right, top in metres of EPSG:326xx


class PhotoError(RuntimeError):
    """A photo could not be read. The message is safe to log."""


@dataclass(frozen=True)
class Scene:
    """One tile of 110 by 110 km from one pass."""

    photo_id: str
    platform: str
    tile: str
    orbit: int
    captured_at: datetime
    processed_at: datetime
    offset: int                 # must be added to the stored numbers

    @property
    def folder(self) -> str:
        return f"tiles/{self.tile[:2]}/{self.tile[2]}/{self.tile[3:]}/{self.photo_id}.SAFE/"


@dataclass(frozen=True)
class Details:
    """What the description of a tile says."""

    folder: str
    crs: str
    left: float
    top: float
    cloud_percent: float
    sun_zenith: float
    sun_azimuth: float
    view_zenith: float
    view_azimuth: float

    @property
    def glare_angle(self) -> float:
        """Degrees between the way to the satellite and the way the sun is mirrored by a flat sea.

        Under about 25 degrees the sea glitters, because waves tilt it. Then a film shows up well,
        but so does everything else that changes the waves.
        """
        sun, view = math.radians(self.sun_zenith), math.radians(self.view_zenith)
        between = math.radians(self.sun_azimuth - self.view_azimuth)
        cosine = math.cos(sun) * math.cos(view) - math.sin(sun) * math.sin(view) * math.cos(between)
        return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


@dataclass(frozen=True)
class Photo:
    """A part of a scene. With a folder, the numbers lie on the disk, and only what is asked for takes memory."""

    stored: np.ndarray          # uint16, 11 bands as in the archive. 0 is outside the track of the satellite
    clear: np.ndarray           # bool, seen and without cloud
    bounds: Bounds
    step_m: int
    scene: Scene
    details: Details

    def bands(self, rows: slice = slice(None), columns: slice = slice(None)) -> np.ndarray:
        """The light of the sea without that of the air, float32. NaN outside the track."""
        stored = np.asarray(self.stored[:, rows, columns])
        result = np.full(stored.shape, np.nan, dtype=np.float32)
        for band, values in enumerate(stored):
            light = without_air((values.astype(np.float32) + self.scene.offset) / 10000, band, self.details)
            np.copyto(result[band], light, where=values > 0)
        return result


def _ask(session: Any, url: str, **options: Any) -> requests.Response:
    problem = ""
    for number in range(TRIES):
        if number:
            time.sleep(2 ** number)
        try:
            answer = session.get(url, timeout=TIMEOUT, **options)
        except requests.RequestException as exc:
            problem = type(exc).__name__
            continue
        if answer.status_code == 200:
            return answer
        problem = f"status {answer.status_code}"
        if answer.status_code < 500 and answer.status_code not in (408, 429):
            break
    raise PhotoError(f"The photo archive did not answer ({problem}).")


def _names(session: Any, prefix: str) -> List[str]:
    """What lies directly in a folder of the archive."""
    names: List[str] = []
    page: Optional[str] = None
    while True:
        asked = {"prefix": prefix, "delimiter": "/", "maxResults": 1000, **({"pageToken": page} if page else {})}
        answer = _ask(session, LIST_URL, params=asked).json()
        names += answer.get("prefixes", []) + [item["name"] for item in answer.get("items", [])]
        page = answer.get("nextPageToken")
        if not page:
            return names


def _time(text: str) -> datetime:
    return datetime.strptime(text, "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)


def scene_from(name: str) -> Optional[Scene]:
    """The scene a folder belongs to, or None if it is something else."""
    found = NAME.search(name)
    if not found:
        return None
    platform, captured, baseline, orbit, tile, processed = found.groups()
    # Since baseline 04.00 (January 2022) every number is stored 1000 higher.
    return Scene(found.group(0), "sentinel-2" + platform[2].lower(), tile, int(orbit), _time(captured),
                 _time(processed), -1000 if int(baseline) >= 400 else 0)


def find_photos(tile: str, start: datetime, end: datetime, session: Any = None) -> List[Scene]:
    """The scenes of a tile, oldest first. Of a scene that was processed twice, only the last one."""
    session = session or requests.Session()
    latest: Dict[datetime, Scene] = {}
    for name in _names(session, f"tiles/{tile[:2]}/{tile[2]}/{tile[3:]}/"):
        scene = scene_from(name)
        if scene and start <= scene.captured_at < end:
            known = latest.get(scene.captured_at)
            if known is None or known.processed_at < scene.processed_at:
                latest[scene.captured_at] = scene
    return [latest[when] for when in sorted(latest)]


def square_of(tile: str) -> Bounds:
    """The square of 100 km that a tile is named after, for zone 39 and the latitudes of the Caspian.

    The tiles are 10 km larger and overlap. Each is only used for its own square, so nothing is found twice.
    """
    left = ("STUVWXYZ".index(tile[3]) + 1) * SQUARE_M
    bottom = ("ABCDEFGHJKLMNPQRSTUV".index(tile[4]) + 40) * SQUARE_M      # E is 4.4 million metres north
    return left, bottom, left + SQUARE_M, bottom + SQUARE_M


@lru_cache(maxsize=1)
def watched_tiles() -> Dict[str, Bounds]:
    """The tiles that show watched sea, and the box around that sea inside of their squares."""
    boxes = {}
    for column in "STUVWXYZ":
        for row in "ABCDEFGHJKLMNPQRSTUV":
            tile = f"39{'S' if row in 'ABCD' else 'T'}{column}{row}"
            left, _, _, top = bounds = square_of(tile)
            sea = sea_mask(bounds)
            if sea.any():
                rows, columns = np.flatnonzero(sea.any(axis=1)), np.flatnonzero(sea.any(axis=0))
                boxes[tile] = (left + columns[0] * GRID_M, top - (rows[-1] + 1) * GRID_M,
                               left + (columns[-1] + 1) * GRID_M, top - rows[0] * GRID_M)
    return boxes


@lru_cache(maxsize=None)
def _place(tile: str) -> Tuple[Dict[str, Any], float]:
    """The box of a tile as GeoJSON in longitude and latitude, and the watched sea in it in km2."""
    left, bottom, right, top = bounds = watched_tiles()[tile]
    ring = [(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]
    return (transform_geom(CRS, "EPSG:4326", {"type": "Polygon", "coordinates": [ring]}, precision=5),
            round(float(sea_mask(bounds).sum()) * GRID_M ** 2 / 1e6, 1))


def list_photos(start: datetime, end: datetime, session: Any = None) -> List[CatalogueImage]:
    """The photos of the watched sea that were taken in a period."""
    session = session or requests.Session()
    with ThreadPoolExecutor(AT_ONCE) as pool:
        scenes = [scene for found in pool.map(lambda tile: find_photos(tile, start, end, session), watched_tiles())
                  for scene in found]
    return [CatalogueImage(
        image_id=scene.photo_id, platform=scene.platform, captured_at=scene.captured_at, capture_ended_at=scene.captured_at,
        published_at=scene.processed_at, orbit_direction="descending", relative_orbit=scene.orbit,
        footprint=_place(scene.tile)[0], sea_area_km2=_place(scene.tile)[1]) for scene in scenes]


def read_details(scene: Scene, session: Any = None) -> Details:
    session = session or requests.Session()
    folders = [name for name in _names(session, scene.folder + "GRANULE/") if name.endswith("/")]
    if len(folders) != 1:
        raise PhotoError(f"{scene.photo_id} is not complete.")
    return details_from(_ask(session, FILE_URL + folders[0] + "MTD_TL.xml").text, folders[0])


def details_from(text: str, folder: str) -> Details:
    def number(name: str, inside: str = "") -> float:
        found = re.search((f"<{inside}[ >].*?" if inside else "") + rf"<{name}[^>]*>\s*([-\d.]+)\s*</{name}>", text, re.S)
        if not found:
            raise PhotoError(f"The description of a photo has no {name}.")
        return float(found.group(1))

    views = re.findall(r"<Mean_Viewing_Incidence_Angle [^>]*>\s*<ZENITH_ANGLE[^>]*>([-\d.]+)</ZENITH_ANGLE>\s*"
                       r"<AZIMUTH_ANGLE[^>]*>([-\d.]+)</AZIMUTH_ANGLE>", text)
    crs = re.search(r"<HORIZONTAL_CS_CODE>(EPSG:326\d\d)</HORIZONTAL_CS_CODE>", text)
    if not views or not crs:
        raise PhotoError("The description of a photo is not complete.")
    zenith, azimuth = np.array(views, dtype=float).T
    turned = np.radians(azimuth)
    return Details(folder=folder, crs=crs.group(1), left=number("ULX"), top=number("ULY"),
                   cloud_percent=number("CLOUDY_PIXEL_PERCENTAGE"),
                   sun_zenith=number("ZENITH_ANGLE", "Mean_Sun_Angle"),
                   sun_azimuth=number("AZIMUTH_ANGLE", "Mean_Sun_Angle"), view_zenith=float(zenith.mean()),
                   view_azimuth=float(np.degrees(np.arctan2(np.sin(turned).mean(), np.cos(turned).mean())) % 360))


def _mirrored(angle: float) -> float:
    """The share of light that a flat water surface mirrors at this angle (Fresnel)."""
    angle = math.radians(max(angle, 0.01))
    inside = math.asin(math.sin(angle) / WATER)
    return 0.5 * ((math.sin(angle - inside) / math.sin(angle + inside)) ** 2
                  + (math.tan(angle - inside) / math.tan(angle + inside)) ** 2)


def without_air(seen: np.ndarray, band: int, details: Details) -> np.ndarray:
    """Takes out what the air adds to and takes from the light of one band."""
    sun, view = math.radians(details.sun_zenith), math.radians(details.view_zenith)
    between = math.radians(details.sun_azimuth - details.view_azimuth)
    down, up = math.cos(sun), math.cos(view)
    aside = math.sin(sun) * math.sin(view) * math.cos(between)
    straight, by_water = -down * up - aside, down * up - aside    # cosine of the angle it is scattered by
    path = 1 / down + 1 / up
    thickness = SCATTERED[band]
    added = thickness / (4 * down * up) * 0.75 * (
        1 + straight ** 2 + (_mirrored(details.sun_zenith) + _mirrored(details.view_zenith)) * (1 + by_water ** 2))
    from_below = seen / math.exp(-OZONE[band] * path) - added
    # The last part is light that goes from the sea to the air and back to the sea.
    return from_below / (math.exp(-thickness / 2 * path) + 0.9 * thickness * from_below)


def _fetch(session: Any, url: str, target: Path) -> None:
    with _ask(session, url, stream=True) as answer, target.open("wb") as file:
        for block in answer.iter_content(1 << 20):
            file.write(block)


def _close_to(places: np.ndarray, pixels: float, strip: int = 500) -> np.ndarray:
    """What lies within this distance of the places. In strips, because the distances of a whole photo need much memory."""
    result, margin = np.zeros_like(places), math.ceil(pixels)
    for top in range(0, len(places), strip):
        above = max(0, top - margin)
        part = places[above:top + strip + margin]
        if part.any():
            near = ndimage.distance_transform_edt(~part) <= pixels
            result[top:top + strip] = near[top - above:top - above + strip]
    return result


def _layer(path: str, bounds: Bounds, step_m: int, band: int = 1, how: Resampling = Resampling.average) -> np.ndarray:
    """One layer on the asked grid. 0 outside the file."""
    height, width = round((bounds[3] - bounds[1]) / step_m), round((bounds[2] - bounds[0]) / step_m)
    with rasterio.Env(GDAL_CACHEMAX=READ_CACHE), rasterio.open(path, driver="JP2OpenJPEG") as file:
        inside = (max(bounds[0], file.bounds.left), max(bounds[1], file.bounds.bottom),
                  min(bounds[2], file.bounds.right), min(bounds[3], file.bounds.top))
        result = np.zeros((height, width), dtype=np.float32)
        if inside[0] >= inside[2] or inside[1] >= inside[3]:
            return result
        top, left = round((bounds[3] - inside[3]) / step_m), round((inside[0] - bounds[0]) / step_m)
        shape = round((inside[3] - inside[1]) / step_m), round((inside[2] - inside[0]) / step_m)
        part = file.read(band, window=from_bounds(*inside, transform=file.transform), out_shape=shape,
                         resampling=how if file.res[0] < step_m else Resampling.nearest)
        result[top:top + shape[0], left:left + shape[1]] = part
        return result


def read_photo(scene: Scene, details: Details, bounds: Bounds, folder: Optional[Path] = None, step_m: int = 20,
               session: Any = None) -> Photo:
    """The part of a scene inside `bounds`, which must lie on the grid of `step_m`.

    With `folder`, the files are first fetched into it (about 600 MB) and removed one by one, and the
    result lies there too (another 600 MB). The caller removes the folder. Without it, only the needed
    parts are read over the network, which is faster for a small window.
    """
    session = session or requests.Session()
    images = {name[-7:-4]: name for name in _names(session, details.folder + "IMG_DATA/") if name.endswith(".jp2")}
    masks = [name for name in _names(session, details.folder + "QI_DATA/") if name.endswith("MSK_CLASSI_B00.jp2")]
    if not set(BANDS) <= set(images):
        raise PhotoError(f"{scene.photo_id} is not complete.")
    shape = len(BANDS), round((bounds[3] - bounds[1]) / step_m), round((bounds[2] - bounds[0]) / step_m)
    stored = (np.lib.format.open_memmap(folder / "photo.npy", "w+", np.uint16, shape) if folder
              else np.zeros(shape, np.uint16))

    def read(name: str, layers: Tuple[int, ...], how: Resampling) -> List[np.ndarray]:
        if folder is None:
            return [_layer("/vsicurl/" + FILE_URL + name, bounds, step_m, layer, how) for layer in layers]
        target = folder / name.rsplit("/", 1)[1]
        _fetch(session, FILE_URL + name, target)
        try:
            return [_layer(str(target), bounds, step_m, layer, how) for layer in layers]
        finally:
            target.unlink()

    def one(band: int) -> None:
        stored[band] = np.round(read(images[BANDS[band]], (1,), Resampling.average)[0])

    try:
        with ThreadPoolExecutor(1 if folder else AT_ONCE) as pool:      # a whole band takes memory while it is read
            list(pool.map(one, range(len(BANDS))))
        clear = np.ones(shape[1:], bool)
        for band in range(len(BANDS)):
            clear &= stored[band] > 0
        cloud = np.zeros_like(clear)
        if masks:
            for layer in read(masks[0], (1, 2), Resampling.nearest):
                cloud |= layer > 0
        if HIGH_CLOUDS in images:
            high = read(images[HIGH_CLOUDS], (1,), Resampling.nearest)[0]
            if (high > 0).any():
                cloud |= high > np.percentile(high[high > 0], 5) + HIGH_CLOUD * 10000
        if scene.offset:        # in older photos 0 is also the darkest water, so the edge of the track is not known
            cloud |= ~clear
        clear &= ~_close_to(cloud, CLOUD_MARGIN_M / step_m)
    except rasterio.errors.RasterioError as exc:
        raise PhotoError(f"{scene.photo_id} cannot be read ({type(exc).__name__}).") from exc
    return Photo(stored, clear, bounds, step_m, scene, details)
