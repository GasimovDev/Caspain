"""
Builds src/forecasting/coast.tif: where the whole Caspian is today, and where its dry seabed is.

The result is committed. The sea falls, so run this again each year, after changing SUMMER:

    python tools/build_coast.py <folder with the four tiles of the water map>

It needs scipy besides the server packages, a login for Copernicus in CDSE_CLIENT_ID and
CDSE_CLIENT_SECRET (about 260 of the free monthly units, once: the photos are kept in the same folder), and four files from
https://global-surface-water.appspot.com/download, "occurrence", version 1.4:
40E_50N, 50E_50N, 40E_40N and 50E_40N, named like 40E_50N.tif (about 220 MB).

Each square of 500 m is 0 for land, 1 for sea and 2 for dry seabed. Sea is what was water on
photos of at least MONTHS_WET months of SUMMER and belongs to the one water body that contains
SEED. One month is enough where water was seen ALWAYS_WET percent of the time before 2022, and
one quarter of the square where it was never dry. Dry
seabed is land that was water at least WET_SHARE percent of the time between 1984 and 2021, is
joined to today's sea and lies within REACH_M of it.

Sources: Copernicus Sentinel-2 data [2026]. EC JRC/Google, Global Surface Water 1.4,
https://doi.org/10.1038/nature20584
"""

import io
import sys
import tarfile
from pathlib import Path

import numpy as np
import rasterio
import requests
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import Resampling, transform
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.area.area import CRS  # noqa: E402
from src.images.radar import Copernicus, crs_address  # noqa: E402

TARGET = Path(__file__).resolve().parent.parent / "src" / "forecasting" / "coast.tif"
# The sun glares on the open sea in some months, so one or two of them are not enough.
SUMMER = [f"2026-{month:02}-01" for month in range(6, 12)]     # the first day of each month, and of the one after the last
LEFT, BOTTOM, RIGHT, TOP = 140_000, 4_030_000, 840_000, 5_250_000
CELL_M, PHOTO_M, PIECE = 500, 250, 2440     # PIECE is the height of one request in photo pixels
TILES = ("40E_50N", "50E_50N", "40E_40N", "50E_40N")
SEED = (51.05, 42.50)                       # open sea, longitude and latitude
MONTHS_WET = 2
WET_SHARE, ALWAYS_WET = 10, 95             # percent
REACH_M = 60_000
UNKNOWN, LAND, WATER = 0, 1, 2

# Water is dark in the near infrared, so green is much brighter than it. Clouds and shadows are left out.
SCRIPT = """//VERSION=3
function setup() { return { input: ["B03", "B11", "SCL", "dataMask"], output: { bands: 1, sampleType: "UINT8" } }; }
function evaluatePixel(s) {
  if (!s.dataMask || [0, 1, 3, 8, 9, 10].indexOf(s.SCL) >= 0) return [0];
  return [(s.B03 - s.B11) / (s.B03 + s.B11 + 1e-6) > 0.1 ? 2 : 1];
}"""


def photos_of(service: Copernicus, folder: Path, start: str, end: str) -> np.ndarray:
    """The clearest photo of a month for each place, as UNKNOWN, LAND or WATER."""
    kept = folder / f"photos-{start}.npy"
    if kept.exists():
        return np.load(kept)
    width, height = (RIGHT - LEFT) // PHOTO_M, (TOP - BOTTOM) // PHOTO_M
    result = np.zeros((height, width), np.uint8)
    for row in range(0, height, PIECE):
        for column in range(0, width, width // 2):
            top, left = TOP - row * PHOTO_M, LEFT + column * PHOTO_M
            answer = service.process({
                "input": {"bounds": {"bbox": [left, top - PIECE * PHOTO_M, left + width // 2 * PHOTO_M, top],
                                     "properties": {"crs": crs_address()}},
                          "data": [{"type": "sentinel-2-l2a", "dataFilter": {
                              "timeRange": {"from": f"{start}T00:00:00Z", "to": f"{end}T00:00:00Z"},
                              "mosaickingOrder": "leastCC"}}]},
                "output": {"width": width // 2, "height": PIECE,
                           "responses": [{"identifier": "default", "format": {"type": "image/tiff"}}]},
                "evalscript": SCRIPT})
            with tarfile.open(fileobj=io.BytesIO(answer)) as parts:
                picture = parts.extractfile(next(name for name in parts.getnames() if name.endswith(".tif"))).read()
            with MemoryFile(picture) as memory, memory.open(driver="GTiff") as file:
                result[row:row + PIECE, column:column + width // 2] = file.read(1)
            print(f"{start}: piece {row}, {column} read, {service.units_spent:.0f} units so far", flush=True)
    np.save(kept, result)
    return result


def joined(squares: np.ndarray, seeds: np.ndarray) -> np.ndarray:
    """The groups of squares that contain at least one of the seeds."""
    groups, _ = ndimage.label(squares)
    return np.isin(groups, np.setdiff1d(np.unique(groups[seeds]), [0]))


def once_water(folder: Path, grid: rasterio.Affine, size: tuple) -> np.ndarray:
    """How often each square was water between 1984 and 2021, in percent."""
    share, found = np.zeros(size, np.uint8), np.zeros(size, bool)
    for tile in TILES:
        with rasterio.open(folder / f"{tile}.tif") as file, WarpedVRT(
                file, crs=CRS, transform=grid, width=size[1], height=size[0], resampling=Resampling.average,
                src_nodata=255, nodata=255) as part:
            values = part.read(1)
        known = values <= 100
        found |= known
        share[known] = np.maximum(share[known], values[known])
    # Where two files meet is a gap of one square. It gets the value of the nearest square.
    rows, columns = ndimage.distance_transform_edt(~found, return_distances=False, return_indices=True)
    return share[rows, columns]


def main(folder: Path) -> None:
    service = Copernicus(requests.Session())
    photos = np.stack([photos_of(service, folder, *month) for month in zip(SUMMER, SUMMER[1:])])
    size, step = ((TOP - BOTTOM) // CELL_M, (RIGHT - LEFT) // CELL_M), CELL_M // PHOTO_M

    def squares(pixels: np.ndarray, part: float = 0.5) -> np.ndarray:
        return pixels.reshape(size[0], step, size[1], step).mean(axis=(1, 3)) >= part

    grid = from_origin(LEFT, TOP, CELL_M, CELL_M)
    share, months = once_water(folder, grid, size), (photos == WATER).sum(axis=0)
    # One wet month is not enough on the flat shore, which a storm covers for days. It is enough in the open sea, which
    # looks like land in months when the sun glares on it.
    water = (squares(months >= MONTHS_WET) | (squares(months >= 1) & (share >= ALWAYS_WET))
             | (squares(months >= 1, part=1 / step ** 2) & (share == 100)))
    seen = squares((photos != UNKNOWN).any(axis=0))
    (x,), (y,) = transform("EPSG:4326", CRS, [SEED[0]], [SEED[1]])
    seed = np.zeros(size, bool)
    seed[int((TOP - y) // CELL_M), int((x - LEFT) // CELL_M)] = True
    sea = joined(water, seed)
    dry = seen & ~water & (share >= WET_SHARE)
    dry &= ndimage.distance_transform_edt(~sea) * CELL_M <= REACH_M
    dry = joined(ndimage.binary_opening(dry) | sea, sea) & ~sea

    result = np.where(sea, 1, np.where(dry, 2, 0)).astype(np.uint8)
    with rasterio.open(TARGET, "w", driver="GTiff", width=size[1], height=size[0], count=1, dtype="uint8", crs=CRS,
                       transform=grid, nbits=2, compress="deflate") as out:
        out.write(result, 1)
        out.update_tags(SOURCE="Copernicus Sentinel-2 data [2026]; EC JRC/Google, Global Surface Water 1.4",
                        SUMMER=f"{SUMMER[0]} to {SUMMER[-1]}")
    print(f"{sea.sum() * CELL_M ** 2 / 1e6:,.0f} km2 of sea, {dry.sum() * CELL_M ** 2 / 1e6:,.0f} km2 of dry seabed, "
          f"{(~seen).mean():.2%} of the map without a clear photo, {service.units_spent:.0f} units, "
          f"{TARGET.stat().st_size / 1000:.0f} kB")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
