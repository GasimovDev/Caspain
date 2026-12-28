"""
Draws the check of one stored image, so that a person can judge the possible slicks.

    python tools/draw_check.py <image id> <folder>

It needs the same settings as the worker. The folder gets one PNG of the whole image with the
outlines in red, and one PNG for each patch, which is the picture that a reviewer sees.
"""

import sys
from pathlib import Path

import numpy as np
import rasterio
from affine import Affine
from rasterio.warp import transform_geom
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.area.area import CRS  # noqa: E402
from src.detection.detector import halve  # noqa: E402
from src.detection.picture import draw, rim  # noqa: E402
from src.images import files  # noqa: E402
from src.storage.db import open_database  # noqa: E402

DARKEST_DB, BRIGHTEST_DB = -32.0, -12.0
NO_DATA_GREY, RED = 90, (255, 40, 40)


def picture(vv: np.ndarray) -> np.ndarray:
    """Shades of grey on the 80 m grid, smoothed like the detector does it."""
    power, sea = halve(vv)
    smooth = ndimage.uniform_filter(power, 3) / np.maximum(ndimage.uniform_filter(sea.astype(np.float32), 3), 1e-6)
    db = 10 * np.log10(np.maximum(smooth, 1e-6))
    grey = np.clip((db - DARKEST_DB) / (BRIGHTEST_DB - DARKEST_DB) * 255, 0, 255)
    return np.where(sea, grey, NO_DATA_GREY).astype(np.uint8)


def save(grey: np.ndarray, red: np.ndarray, path: Path, place: Affine) -> None:
    colours = np.stack([np.where(red, colour, grey) for colour in RED]).astype(np.uint8)
    with rasterio.open(path, "w", driver="PNG", width=grey.shape[1], height=grey.shape[0], count=3,
                       dtype="uint8", transform=place) as out:
        out.write(colours)
    path.with_name(path.name + ".aux.xml").unlink(missing_ok=True)


def main(image_id: str, folder: Path) -> None:
    db = open_database()
    image = db.image(image_id)
    if image is None or image["check_state"] != "done":
        sys.exit(f"Image {image_id} has not been checked.")
    patches = db.patches_of(image_id)
    db.close()

    folder.mkdir(parents=True, exist_ok=True)
    outlines = [patch["outline"] for patch in patches]
    with files.open_file(image["file_key"]) as stored, rasterio.open(stored) as file:
        grey, place = picture(file.read(1)), file.transform @ Affine.scale(2)
        rims = rim([transform_geom("EPSG:4326", CRS, outline) for outline in outlines], grey.shape, place)
        save(grey, rims, folder / f"{image_id}.png", place)
        for number, patch in enumerate(patches):
            png = draw(file, patch["outline"], outlines[:number] + outlines[number + 1:])
            (folder / f"{patch['patch_id']}.png").write_bytes(png)
            print(f"{patch['patch_id']}.png  score {patch['score']}, {patch['area_km2']} km2, {patch['contrast_db']} dB, "
                  f"wind {patch['wind_ms']} m/s, {patch['centre_lat']} N {patch['centre_lon']} E")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], Path(sys.argv[2]))
