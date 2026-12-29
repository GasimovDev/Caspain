"""
Puts a radar image that somebody sent us on our grid, whatever satellite it comes from.

The result is like the files of radar.py: a GeoTIFF on the grid of src/area, with watched sea
only. It has one band. A pixel holds round((dB + 60) * 500), and 0 means no data.

The file is not trusted. It is opened as a GeoTIFF and as nothing else, because other formats
can point to files of this server, and it is read in small pieces.
"""

from __future__ import annotations

import hashlib
import json
import math
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

import numpy as np
import rasterio
from affine import Affine, AffineError
from rasterio._err import CPLE_BaseError     # rasterio passes some errors of GDAL on as they are
from rasterio.control import GroundControlPoint
from rasterio.enums import ColorInterp, MaskFlags
from rasterio.errors import RasterioError
from rasterio.transform import GCPTransformer, from_origin
from rasterio.warp import Resampling, reproject, transform
from rasterio.windows import Window
from scipy.spatial import ConvexHull, QhullError

from src.area.area import CRS, GRID_M, MIN_SEA_KM2, Bounds, sea_mask, sea_part

VALUES = ("db", "power", "amplitude")
MOST_PIXELS = 2_000_000_000
MOST_BLOCK_BYTES = 200_000_000     # the smallest part of a file that can be unpacked alone
COARSEST_M = 100.0
MIN_VALID_SHARE = 0.01
MOST_GRID_PIXELS = 80_000_000      # 128,000 km2. The worker looks through all of it at once, in 1 GB of memory
MOST_MISFIT_M = 200.0              # of ground control points, 5 pixels of our grid
DARKEST_DB = -100.0                # less than that is no brightness but a sign for "no data"
CALIBRATED_DB = (-45.0, 5.0)       # the middle brightness of the sea, in any radar image
PIECE = 1024                       # pixels of our grid that are made at once, 41 km
BLOCK = 512
ROWS_AT_ONCE = 1024                # of the file, or fewer if they are long
PIXELS_AT_ONCE = 20_000_000
OUTLINE_EVERY = 8                  # rows of our grid, 320 m
CACHE_MB = 32

_DAMAGED = "The GeoTIFF is damaged or was cut off on the way. Please send it again."
_NO_PLACE = ("The place of the image on Earth cannot be worked out. Please check its map projection or its ground control "
             "points.")


class ReceivedError(ValueError):
    """The image cannot be used. The message says why, and is safe to show and to log."""


@dataclass(frozen=True)
class Placed:
    footprint: Dict[str, Any]   # GeoJSON, longitude and latitude: around all pixels with data
    sea_area_km2: float         # watched sea in the footprint
    valid_share: float          # how much of it has data
    sea_db: float               # the middle brightness of the sea


@contextmanager
def _blame(sentence: str) -> Iterator[None]:
    """Turns an error of GDAL into a sentence for the sender."""
    try:
        yield
    except (RasterioError, CPLE_BaseError, AffineError):
        raise ReceivedError(sentence) from None


class _Place:
    """Where the pixels of a file lie, in the metres of our grid."""

    def __init__(self, file: rasterio.DatasetReader):
        self._affine, self._points, self.crs = file.transform, [], file.crs
        if file.crs is None:
            self._points, self.crs = file.gcps
        if self.crs is None or (file.crs is None and len(self._points) < 4) or (
                file.crs is not None and file.transform.is_identity):
            raise ReceivedError("The file does not say where it lies on Earth. It needs a map projection or ground "
                                "control points.")
        self._of_points = GCPTransformer(self._points) if self._points else None
        if self._points:
            self._check_points()

    def _check_points(self) -> None:
        """The place comes from a smooth curve through all points. One that is wrong pulls everything with it."""
        x, y = self.metres(np.array([point.col for point in self._points]), np.array([point.row for point in self._points]))
        right_x, right_y = transform(self.crs, CRS, [point.x for point in self._points], [point.y for point in self._points])
        worst = np.hypot(x - right_x, y - right_y).max()
        if not np.isfinite(worst):
            raise ReceivedError(_NO_PLACE)
        if worst > MOST_MISFIT_M:
            raise ReceivedError(f"The ground control points do not fit together. With them the image would lie up to "
                                f"{worst / 1000:.1f} km beside its place. Please export it with a map projection, or with "
                                "more control points.")

    def metres(self, columns: np.ndarray, rows: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        if self._of_points:
            x, y = self._of_points.xy(rows, columns, offset="ul")
        else:
            x, y = self._affine @ (columns, rows)
        return tuple(np.asarray(part) for part in transform(self.crs, CRS, x, y))

    def pixels(self, x: np.ndarray, y: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """Columns and rows, with their fractions."""
        x, y = (np.asarray(part) for part in transform(CRS, self.crs, x, y))
        if self._of_points:
            rows, columns = self._of_points.rowcol(x, y, op=lambda value: value)
            return np.asarray(columns), np.asarray(rows)
        return ~self._affine @ (x, y)

    def of_part(self, column: int, row: int, by: Tuple[int, int]) -> Dict[str, Any]:
        """The place of a part of the file that starts there, with `by` pixels averaged into one."""
        if self._points:
            return {"gcps": [GroundControlPoint((point.row - row) / by[1], (point.col - column) / by[0], point.x, point.y)
                             for point in self._points]}
        return {"src_transform": self._affine @ Affine.translation(column, row) @ Affine.scale(*by)}


def received_id(satellite: str, original_sha256: str, told: Mapping[str, Any]) -> str:
    """The ID of an image that was sent to us. `told` is all that was said about the file.

    The same call always gives the same ID, so an image that is sent twice is kept once. A call that
    corrects something gives another one.
    """
    captured_at: datetime = told["captured_at"].astimezone(timezone.utc)
    said = json.dumps([original_sha256, {**told, "captured_at": captured_at.isoformat()}], sort_keys=True)
    return f"{satellite}_{captured_at:%Y%m%dT%H%M%S}_{hashlib.sha256(said.encode()).hexdigest()[:12]}"


def place_on_grid(source: Path, target: Path, *, values: str, factor: float = 1.0, band: int = 1,
                  image_id: str, polarisation: str) -> Placed:
    """Writes the image in `source` to `target` on our grid.

    `values` says what the numbers in the file are. With "power" the brightness is factor * number,
    with "amplitude" it is factor * number squared, and with "db" the number is taken as it is.
    Raises ReceivedError if the image cannot be used, and OSError if there is no room for `target`. Then no
    `target` is left.
    """
    try:
        with rasterio.Env(GDAL_CACHEMAX=CACHE_MB, GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_PAM_ENABLED=False):
            with _opened(source, band) as file:
                with _blame(_NO_PLACE):
                    image = _Reader(file, values, factor, band)
                return _place(image, target, {"IMAGE_ID": image_id, "ENCODING": "dB = value / 500 - 60, 0 = no data"},
                              polarisation)
    except BaseException as exc:
        target.unlink(missing_ok=True)
        if isinstance(exc, (RasterioError, CPLE_BaseError)):       # reading has its own sentences
            raise OSError(f"Our copy of the image could not be written: {exc}") from None
        raise


def _opened(source: Path, band: int) -> rasterio.DatasetReader:
    try:
        file = rasterio.open(source, driver="GTiff")
    except RasterioError:
        raise ReceivedError("The file is not a GeoTIFF, or it is damaged.") from None
    try:
        _check(file, band)
    except BaseException:
        file.close()
        raise
    return file


def _check(file: rasterio.DatasetReader, band: int) -> None:
    if {ColorInterp.red, ColorInterp.green, ColorInterp.blue} <= set(file.colorinterp):
        raise ReceivedError("This is a colour photo. Only radar images can be used, because the detector looks for "
                            "places that send back less radar.")
    if not 1 <= band <= file.count:
        raise ReceivedError(f"The file has {file.count} band{'s' if file.count > 1 else ''}, so there is no band {band}.")
    kind = file.dtypes[band - 1]
    if "complex" in kind:
        raise ReceivedError("The file holds numbers with a phase (SLC). Please send the detected image (GRD), with one "
                            "brightness for each pixel.")
    if file.width * file.height > MOST_PIXELS:
        raise ReceivedError(f"The image has more than {MOST_PIXELS:,} pixels. Please send it with larger pixels, "
                            "for example of 20 m.")
    height, width = file.block_shapes[band - 1]
    if height * width * np.dtype(kind).itemsize * file.count > MOST_BLOCK_BYTES:
        raise ReceivedError("The tiles inside the file are too large. Please store it in small ones, for example with "
                            "gdal_translate -co TILED=YES.")


class _Reader:
    """Reads parts of the file as brightness, with pixels of just under 40 m."""

    def __init__(self, file: rasterio.DatasetReader, values: str, factor: float, band: int):
        self._file, self._values, self._factor, self._band = file, values, factor, band
        self.width, self.height, self.place = file.width, file.height, _Place(file)
        flags = file.mask_flag_enums[band - 1]
        self._masked = MaskFlags.per_dataset in flags or MaskFlags.alpha in flags
        self._nothing = file.nodatavals[band - 1]
        middle = np.array([self.width / 2, self.width / 2 + 1, self.width / 2]), \
            np.array([self.height / 2, self.height / 2, self.height / 2 + 1])
        x, y = self.place.metres(*middle)
        sizes = np.hypot(x[1:] - x[0], y[1:] - y[0])
        if not np.isfinite(sizes).all() or not sizes.min() > 0:
            raise ReceivedError(_NO_PLACE)
        if sizes.max() > COARSEST_M:
            raise ReceivedError(f"The pixels are larger than {COARSEST_M:.0f} m. The detector works with {2 * GRID_M} m, "
                                "so it would miss most slicks.")
        self.by = tuple(max(1, math.floor(GRID_M / size + 0.05)) for size in sizes)

    def outline(self) -> Tuple[np.ndarray, np.ndarray]:
        """Points along the edge of the image, in metres."""
        along = np.linspace(0, 1, 25)
        columns = np.concatenate([along, np.ones(25), along[::-1], np.zeros(25)]) * self.width
        rows = np.concatenate([np.zeros(25), along, np.ones(25), along[::-1]]) * self.height
        return self.place.metres(columns, rows)

    def onto(self, bounds: Bounds, shape: Tuple[int, int]) -> Optional[np.ndarray]:
        """The brightness as power on a part of our grid, NaN without data. None if the image is not there."""
        left, bottom, right, top = bounds
        x, y = np.meshgrid(np.linspace(left, right, 9), np.linspace(bottom, top, 9))
        columns, rows = self.place.pixels(x.ravel(), y.ravel())
        if not (np.isfinite(columns).all() and np.isfinite(rows).all()):
            return None
        first, last = [], []
        for places, size, by in ((columns, self.width, self.by[0]), (rows, self.height, self.by[1])):
            margin = 4 * by
            first.append(int(max(0, math.floor((places.min() - margin) / by) * by)))
            last.append(int(min(size // by * by, math.ceil((places.max() + margin) / by) * by)))
        if first[0] >= last[0] or first[1] >= last[1]:
            return None
        power = self._averaged(first[0], first[1], last[0] - first[0], last[1] - first[1])
        out = np.full(shape, np.nan, np.float32)
        reproject(power, out, src_crs=self.place.crs, dst_crs=CRS, dst_transform=from_origin(left, top, GRID_M, GRID_M),
                  src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.bilinear,
                  **self.place.of_part(first[0], first[1], self.by))
        return out

    def _averaged(self, column: int, row: int, width: int, height: int) -> np.ndarray:
        """The mean power of blocks of pixels.

        A block needs a number above 0 in half of its pixels. Other zeros in it count as dark, because software
        that takes the noise away leaves them in dark water. A block of zeros is an empty part of the image.
        """
        across, down = self.by
        power = np.empty((height // down, width // across), np.float32)
        at_once = max(1, min(ROWS_AT_ONCE, PIXELS_AT_ONCE // width) // down)
        for start in range(0, len(power), at_once):
            lines = min(at_once, len(power) - start)
            part, valid = self._power(Window(column, row + start * down, width, lines * down))
            blocks = (lines, down, power.shape[1], across)
            seen = (part > 0).reshape(blocks).sum((1, 3))
            count = valid.reshape(blocks).sum((1, 3))
            total = part.reshape(blocks).sum((1, 3))
            power[start:start + lines] = np.where(2 * seen >= down * across, total / np.maximum(count, 1), np.nan)
        return power

    def _power(self, window: Window) -> Tuple[np.ndarray, np.ndarray]:
        """The brightness as power, and which pixels hold data. Many files do not say which number means "no data"."""
        with _blame(_DAMAGED):
            numbers = self._file.read(self._band, window=window)
            mask = self._file.read_masks(self._band, window=window) > 0 if self._masked else True
        valid = np.isfinite(numbers) & mask
        if self._nothing is not None:
            valid &= numbers != self._nothing
        numbers = np.where(valid, numbers, 0).astype(np.float32)
        with np.errstate(over="ignore"):
            if self._values == "db":
                valid &= (numbers != 0) & (numbers > DARKEST_DB)
                power = 10 ** (np.where(valid, numbers, 0) / 10)
            else:
                numbers = np.maximum(numbers, 0)
                power = self._factor * (numbers if self._values == "power" else numbers * numbers)
        valid &= np.isfinite(power)
        return np.where(valid, power, 0).astype(np.float32), valid


def _place(image: _Reader, target: Path, tags: Dict[str, str], polarisation: str) -> Placed:
    with _blame(_NO_PLACE):
        x, y = image.outline()
    usable = np.isfinite(x) & np.isfinite(y)
    outline = _around(np.column_stack([x[usable], y[usable]]))
    if outline is None:
        raise ReceivedError(_NO_PLACE)
    sea = sea_part(outline)
    if sea is None:
        raise ReceivedError(_elsewhere(x, y))

    left, bottom, right, top = sea.bounds
    width, height = round((right - left) / GRID_M), round((top - bottom) / GRID_M)
    if width * height > MOST_GRID_PIXELS:
        raise ReceivedError("The image shows too much of the sea at once. Please cut it into parts of at most 300 km by "
                            "300 km.")
    levels, with_data = np.zeros(65536, np.int64), []
    with rasterio.open(target, "w", driver="GTiff", width=width, height=height, count=1, dtype="uint16", crs=CRS,
                       transform=from_origin(left, top, GRID_M, GRID_M), nodata=0, compress="deflate", predictor=2,
                       tiled=True, blockxsize=BLOCK, blockysize=BLOCK) as file:
        file.update_tags(**tags)
        file.descriptions = (polarisation,)
        for row in range(0, height, PIECE):
            for column in range(0, width, PIECE):
                window = Window(column, row, min(PIECE, width - column), min(PIECE, height - row))
                west, north = left + column * GRID_M, top - row * GRID_M
                piece = (west, north - window.height * GRID_M, west + window.width * GRID_M, north)
                with _blame(_NO_PLACE):
                    power = image.onto(piece, (window.height, window.width))
                if power is None:
                    continue
                valid = np.isfinite(power)
                with_data += _corners(valid, west, north)
                valid &= sea_mask(piece)
                level = np.zeros(power.shape, np.uint16)
                level[valid] = np.clip(np.round((10 * np.log10(np.maximum(power[valid], 1e-9)) + 60) * 500), 1, 65535)
                levels += np.bincount(level.ravel(), minlength=65536)
                file.write(level, 1, window=window)
    levels[0] = 0
    _read_back(target, int(levels.sum()))

    footprint = _around(np.array(with_data)) if len(with_data) > 2 else None
    if footprint is None or not levels.any():
        raise ReceivedError("The image has no data over the watched sea.")
    sea = sea_part(footprint)
    if sea is None:
        raise ReceivedError(f"The image has data for less than {MIN_SEA_KM2:.0f} km2 of the watched sea.")
    valid_share = min(1.0, float(levels.sum()) * GRID_M ** 2 / 1e6 / sea.area_km2)
    if valid_share < MIN_VALID_SHARE:
        raise ReceivedError("The image has no data over the watched sea.")
    middle = float(np.searchsorted(levels.cumsum(), levels.sum() / 2)) / 500 - 60
    if not CALIBRATED_DB[0] <= middle <= CALIBRATED_DB[1]:
        raise ReceivedError(
            f"The numbers do not look calibrated. Check `values` and `factor`. With them the sea has {middle:.0f} dB, "
            f"and in a radar image it has between {CALIBRATED_DB[0]:.0f} and {CALIBRATED_DB[1]:.0f} dB.")
    return Placed(footprint=footprint, sea_area_km2=sea.area_km2, valid_share=round(valid_share, 3),
                  sea_db=round(middle, 1))


def _read_back(target: Path, with_data: int) -> None:
    """A disk that is full can cut the end of a file off without any error."""
    with rasterio.open(target) as file:
        found = sum(int(np.count_nonzero(file.read(1, window=window))) for _, window in file.block_windows(1))
    if found != with_data:
        raise OSError("Our copy of the image could not be written: some of its pixels are missing")


def _corners(valid: np.ndarray, west: float, north: float) -> List[Tuple[float, float]]:
    """The left and right end of the data in some rows of a part of the grid. They are enough for an outline."""
    rows = np.flatnonzero(valid.any(axis=1))
    found = []
    for row in {*rows[::OUTLINE_EVERY], *rows[-1:]}:
        columns = np.flatnonzero(valid[row])
        found += [(west + column * GRID_M, north - edge * GRID_M)
                  for column in (columns[0], columns[-1] + 1) for edge in (row, row + 1)]
    return found


def _around(points: np.ndarray) -> Optional[Dict[str, Any]]:
    """The smallest shape without dents around points in metres, as GeoJSON in longitude and latitude."""
    try:
        ring = points[ConvexHull(points).vertices]
    except (QhullError, ValueError):       # fewer than three points, or all on one line
        return None
    longitude, latitude = transform(CRS, "EPSG:4326", *np.vstack([ring, ring[:1]]).T)
    return {"type": "Polygon", "coordinates": [[[round(a, 5), round(b, 5)] for a, b in zip(longitude, latitude)]]}


def _elsewhere(x: np.ndarray, y: np.ndarray) -> str:
    (longitude,), (latitude,) = transform(CRS, "EPSG:4326", [float(np.nanmean(x))], [float(np.nanmean(y))])
    return (f"The image shows less than {MIN_SEA_KM2:.0f} km2 of the watched sea. Its middle lies at "
            f"{latitude:.2f} N, {longitude:.2f} E.")
