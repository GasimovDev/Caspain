"""
Builds src/area/sea_mask.tif: which 40 m pixels of the watched area are open sea.

The result is committed, so this only runs again when the area or the source map changes.
It needs scipy besides the server packages, and the six ESA WorldCover 2021 tiles listed in
TILES (about 200 MB) from https://worldcover2021.esa.int/download in one folder:

    python tools/build_sea_mask.py <folder with the tiles>

A pixel is sea if WorldCover says water (class 80), it belongs to the one water body that
contains SEED, and no land lies within SHORE_M. That last rule also drops harbours, small
islands and platforms.

Source: © ESA WorldCover project / Contains modified Copernicus Sentinel data (2021)
processed by ESA WorldCover consortium. Licence CC BY 4.0.
"""

import json
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject, transform, transform_geom
from scipy import ndimage

AREA = Path(__file__).resolve().parent.parent / "src" / "area"
TILES = ("N39E048", "N39E051", "N42E048", "N42E051", "N45E048", "N45E051")
CRS = "EPSG:32639"
GRID_M = 40
SHORE_M = 1000
WATER = 80
SEED = (51.05, 42.50)  # open sea, longitude and latitude


def far_from_land(sea: np.ndarray) -> np.ndarray:
    """Sea pixels with no other surface within SHORE_M, worked out in strips to save memory."""
    reach, step = SHORE_M // GRID_M + 1, 2000
    result = np.zeros_like(sea)
    for top in range(0, sea.shape[0], step):
        first = max(0, top - reach)
        strip = ndimage.distance_transform_edt(sea[first:top + step + reach]) * GRID_M > SHORE_M
        result[top:top + step] = strip[top - first:top - first + step]
    return result


def main(folder: Path) -> None:
    outline = json.loads((AREA / "watch_area.geojson").read_text(encoding="utf-8"))
    shape = transform_geom("EPSG:4326", CRS, outline)
    points = np.vstack([np.array(ring) for polygon in shape["coordinates"] for ring in polygon])
    margin = 5000  # so that land just outside the area also counts as shore
    left, bottom = np.floor((points.min(axis=0) - margin) / GRID_M) * GRID_M
    right, top = np.ceil((points.max(axis=0) + margin) / GRID_M) * GRID_M
    size = int((top - bottom) / GRID_M), int((right - left) / GRID_M)
    grid = from_origin(left, top, GRID_M, GRID_M)

    water = np.zeros(size, dtype="uint8")
    for tile in TILES:
        with rasterio.open(next(folder.glob(f"*{tile}*.tif"))) as source:
            part = np.zeros(size, dtype="uint8")
            reproject(rasterio.band(source, 1), part, dst_transform=grid, dst_crs=CRS,
                      resampling=Resampling.mode, num_threads=4)
        water |= part == WATER
        print(tile, "done")

    labels, _ = ndimage.label(water)
    (x,), (y,) = transform("EPSG:4326", CRS, [SEED[0]], [SEED[1]])
    sea = labels == labels[int((top - y) / GRID_M), int((x - left) / GRID_M)]
    del labels, water
    inside = rasterize([shape], out_shape=size, transform=grid, dtype="uint8").astype(bool)
    mask = far_from_land(sea) & inside

    target = AREA / "sea_mask.tif"
    with rasterio.open(target, "w", driver="GTiff", width=size[1], height=size[0], count=1, dtype="uint8",
                       crs=CRS, transform=grid, nbits=1, compress="deflate", tiled=True) as out:
        out.write(mask.astype("uint8"), 1)
        out.update_tags(SOURCE="ESA WorldCover 2021 v200, CC BY 4.0",
                        CREDIT="© ESA WorldCover project / Contains modified Copernicus Sentinel data (2021) "
                               "processed by ESA WorldCover consortium")
    print(f"{mask.sum() * GRID_M ** 2 / 1e6:,.0f} km2 of sea, {target.stat().st_size / 1000:.0f} kB")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
