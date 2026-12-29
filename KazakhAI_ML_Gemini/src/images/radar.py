"""
Downloads the calibrated pixels of one Sentinel-1 image over the watched sea.

They come from the Sentinel Hub Process API of the Copernicus Data Space, which calibrates
the image and places it on the map. Each request costs processing units from a monthly
quota, so only the part of the image with watched sea is asked for.

The result is a GeoTIFF on the grid of src/area with two bands, VV and VH. A pixel holds
round((dB + 60) * 500). 0 means no data: outside the image, land, coast or outside the
watched area.
"""

from __future__ import annotations

import io
import json
import logging
import os
import tarfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

import numpy as np
import rasterio
import requests
from rasterio.errors import RasterioError
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.windows import Window

from src.area.area import CRS, GRID_M, Bounds, sea_mask, sea_part

logger = logging.getLogger("Radar")

TOKEN_URL = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
PROCESS_URL = "https://sh.dataspace.copernicus.eu/process/v1"
# The service allows 2500. A multiple of the block size keeps the compressed file small.
PIECE_PIXELS = 2048
BLOCK_PIXELS = 512
TRIES = 3
TIMEOUT = (10, 180)      # seconds to connect, seconds to answer
LONGEST_WAIT_S = 120     # a longer wait is left to the worker's next try
MIN_VALID_SHARE = 0.01
# What a pixel costs, measured on 28 December 2026. Only used if the service stops telling.
UNITS_PER_PIXEL = 4 / 3 / 512 ** 2
# The product name up to the orbit and datatake numbers names one acquisition. The last
# part differs between file formats of the same acquisition.
ACQUISITION_LENGTH = 62

# Runs at Copernicus for every pixel. Power can be exactly 0 where the sea is very dark,
# as it is under oil, so 0 becomes the lowest level and not "no data".
EVALSCRIPT = """//VERSION=3
function setup() {
  return {
    input: [{bands: ["VV", "VH", "dataMask"]}],
    output: {id: "default", bands: 2, sampleType: "UINT16"},
    mosaicking: "ORBIT"
  };
}
function level(power) {
  return Math.min(65535, Math.max(1, Math.round((10 * Math.log10(power) + 60) * 500)));
}
function evaluatePixel(samples) {
  for (const s of samples) {
    if (s.dataMask === 1) return [level(s.VV), level(s.VH)];
  }
  return [0, 0];
}
function updateOutputMetadata(scenes, inputMetadata, outputMetadata) {
  const products = [];
  for (const orbit of scenes.orbits) {
    for (const tile of orbit.tiles) products.push(tile.sentinel1ProductId);
  }
  outputMetadata.userData = {products: products};
}
"""


class RadarError(RuntimeError):
    """An image could not be downloaded. The message is safe to show and to log."""

    def __init__(self, message: str, units_spent: float = 0.0):
        super().__init__(message)
        self.units_spent = units_spent


class ServiceError(RadarError):
    """Copernicus is away or refuses to work for us. It says nothing about the image."""


class LoginError(ServiceError):
    """The Copernicus login is missing or wrong."""


@dataclass(frozen=True)
class FetchResult:
    units_spent: float
    valid_share: float  # watched sea with radar data, as a share of the watched sea in the outline


def to_db(stored: np.ndarray) -> np.ndarray:
    """Radar brightness in decibels from stored pixels. No data becomes NaN."""
    return np.where(stored == 0, np.nan, stored / 500.0 - 60.0)


def has_login() -> bool:
    """Whether the settings have a login for Copernicus. Whether it is right shows the first request."""
    return all(os.environ.get(name, "").strip() for name in ("CDSE_CLIENT_ID", "CDSE_CLIENT_SECRET"))


class Copernicus:
    """Logs in, sends requests, repeats them when that can help, and counts the units."""

    def __init__(self, session: Any):
        self._session = session
        self._id = os.environ.get("CDSE_CLIENT_ID", "").strip()
        self._secret = os.environ.get("CDSE_CLIENT_SECRET", "").strip()
        self._token: Optional[str] = None
        self.units_spent = 0.0
        if not self._id or not self._secret:
            raise LoginError("CDSE_CLIENT_ID and CDSE_CLIENT_SECRET are not set.")

    def _log_in(self) -> None:
        answer = self._post(TOKEN_URL, auth=(self._id, self._secret), data={"grant_type": "client_credentials"})
        if answer.status_code in (400, 401):
            raise LoginError("Copernicus refused CDSE_CLIENT_ID and CDSE_CLIENT_SECRET.")
        if answer.status_code != 200:
            raise self._error(answer)
        try:
            self._token = answer.json()["access_token"]
        except (requests.RequestException, KeyError, TypeError):
            raise ServiceError("The answer of the Copernicus login could not be read.") from None

    def _post(self, url: str, **options: Any) -> Any:
        """Sends one request. Repeats it when the service is busy or briefly down."""
        for attempt in range(1, TRIES + 1):
            pause = 5.0 * attempt
            try:
                answer = self._session.post(url, timeout=TIMEOUT, **options)
            except requests.RequestException as exc:
                if attempt == TRIES:
                    raise ServiceError(f"Copernicus cannot be reached: {type(exc).__name__}") from None
            else:
                if answer.status_code == 429:
                    try:
                        pause = float(answer.headers["Retry-After"]) / 1000  # milliseconds
                    except (KeyError, ValueError):
                        pass
                elif answer.status_code < 500:
                    return answer
                if attempt == TRIES or pause > LONGEST_WAIT_S:
                    raise self._error(answer)
            time.sleep(pause)
        raise AssertionError("unreachable")

    def _error(self, answer: Any) -> RadarError:
        try:
            reason = str(answer.json()["error"]["message"])
        except (requests.RequestException, KeyError, TypeError):
            reason = "no reason given"
        for private in (self._token, self._secret, self._id):
            if private:
                reason = reason.replace(private, "***")
        # Refused, too busy or broken: that would happen to any image.
        refused = answer.status_code in (401, 403, 429) or answer.status_code >= 500
        return (ServiceError if refused else RadarError)(
            f"Copernicus answered HTTP {answer.status_code}: {reason[:300]}")

    def process(self, request: Dict[str, Any]) -> bytes:
        for renewed in (False, True):
            if self._token is None:
                self._log_in()
            answer = self._post(PROCESS_URL, json=request, headers={
                "Authorization": f"Bearer {self._token}", "Accept": "application/tar"})
            if answer.status_code != 401 or renewed:
                break
            self._token = None
        if answer.status_code != 200:
            raise self._error(answer)
        self.units_spent += self._price(answer, request)
        return answer.content

    @staticmethod
    def _price(answer: Any, request: Dict[str, Any]) -> float:
        try:
            return float(answer.headers["x-processingunits-spent"])
        except (KeyError, ValueError):
            logger.warning("Copernicus did not send x-processingunits-spent. The units are estimated.")
            return request["output"]["width"] * request["output"]["height"] * UNITS_PER_PIXEL


def crs_address(crs: str = CRS) -> str:
    return f"http://www.opengis.net/def/crs/EPSG/0/{crs.split(':')[1]}"


def _request(image: Mapping[str, Any], bounds: Bounds) -> Dict[str, Any]:
    def text(moment: datetime) -> str:
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    left, bottom, right, top = bounds
    second = timedelta(seconds=1)
    return {
        "input": {
            "bounds": {"bbox": list(bounds),
                       "properties": {"crs": crs_address()}},
            "data": [{
                "type": "sentinel-1-grd",
                # The next image of the same pass starts the moment this one ends.
                "dataFilter": {"timeRange": {"from": text(image["captured_at"] - second),
                                             "to": text(image["capture_ended_at"] - second)},
                               "acquisitionMode": "IW", "polarization": "DV", "resolution": "HIGH"},
                "processing": {"backCoeff": "SIGMA0_ELLIPSOID", "orthorectify": True,
                               "demInstance": "COPERNICUS_30"},
            }],
        },
        "output": {
            "width": round((right - left) / GRID_M), "height": round((top - bottom) / GRID_M),
            "responses": [{"identifier": "default", "format": {"type": "image/tiff"}},
                          {"identifier": "userdata", "format": {"type": "application/json"}}],
        },
        "evalscript": EVALSCRIPT,
    }


def _unpack(content: bytes, shape: Tuple[int, int]) -> Tuple[np.ndarray, List[Any]]:
    """The pixels of one answer and the products they came from."""
    try:
        with tarfile.open(fileobj=io.BytesIO(content)) as tar:
            tiff = tar.extractfile("default.tif").read()
            products = json.loads(tar.extractfile("userdata.json").read())["products"]
        with MemoryFile(tiff) as memory, memory.open() as file:
            pixels = file.read()
    except (tarfile.TarError, KeyError, TypeError, ValueError, RasterioError) as exc:
        raise RadarError(f"The answer from Copernicus could not be read: {type(exc).__name__}") from None
    if pixels.shape != (2, *shape) or pixels.dtype != np.uint16:
        raise RadarError("The answer from Copernicus could not be read: unexpected size or type")
    return pixels, products


def _pieces(width: int, height: int) -> Iterator[Window]:
    for row in range(0, height, PIECE_PIXELS):
        for column in range(0, width, PIECE_PIXELS):
            yield Window(column, row, min(PIECE_PIXELS, width - column), min(PIECE_PIXELS, height - row))


def fetch_image(image: Mapping[str, Any], target: Path, session: Any = None) -> FetchResult:
    """Downloads one image from the `images` table to `target`.

    On any failure it raises RadarError and leaves no file. Whatever ends the download,
    also a stop signal, carries the units spent so far in `units_spent`.
    """
    sea = sea_part(image["footprint"])
    if sea is None:
        raise RadarError("The image shows no watched sea.")
    service = Copernicus(session or requests.Session())
    try:
        with_data = _download(service, image, sea.bounds, target)
        valid_share = min(1.0, with_data * GRID_M ** 2 / 1e6 / sea.area_km2)
        if valid_share < MIN_VALID_SHARE:
            raise RadarError("No radar data returned.")
    except BaseException as exc:
        target.unlink(missing_ok=True)
        exc.units_spent = service.units_spent
        raise
    return FetchResult(units_spent=service.units_spent, valid_share=round(valid_share, 3))


def _download(service: Copernicus, image: Mapping[str, Any], bounds: Bounds, target: Path) -> int:
    """Writes the file piece by piece. Returns the number of pixels with data."""
    left, bottom, right, top = bounds
    width, height = round((right - left) / GRID_M), round((top - bottom) / GRID_M)
    acquisition = image["image_id"][:ACQUISITION_LENGTH]
    with_data = 0
    with rasterio.open(target, "w", driver="GTiff", width=width, height=height, count=2, dtype="uint16",
                       crs=CRS, transform=from_origin(left, top, GRID_M, GRID_M), nodata=0,
                       compress="deflate", predictor=2, tiled=True,
                       blockxsize=BLOCK_PIXELS, blockysize=BLOCK_PIXELS) as file:
        file.update_tags(IMAGE_ID=image["image_id"], ENCODING="dB = value / 500 - 60, 0 = no data",
                         CREDIT="Contains modified Copernicus Sentinel data")
        file.descriptions = ("VV", "VH")
        for window in _pieces(width, height):
            piece = (left + window.col_off * GRID_M, top - (window.row_off + window.height) * GRID_M,
                     left + (window.col_off + window.width) * GRID_M, top - window.row_off * GRID_M)
            sea = sea_mask(piece)
            if not sea.any():
                continue
            pixels, products = _unpack(service.process(_request(image, piece)), sea.shape)
            if pixels.any() and not products or any(
                    str(product)[:ACQUISITION_LENGTH] != acquisition for product in products):
                raise RadarError(f"Copernicus returned pixels of another image: {products}")
            pixels[:, ~sea] = 0
            file.write(pixels, window=window)
            with_data += int((pixels[0] > 0).sum())
    return with_data
