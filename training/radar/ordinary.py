"""
Downloads ordinary radar images of the Caspian and cuts them into pieces for training.

    python radar/ordinary.py <result folder>

The public images show other seas. In the Caspian, the shallow north, new land and calm bays look
dark too, and the first network took them for oil. The images are in sets/radar-ordinary.csv. They
are from other days than the images with which the network is tested. Pieces around Baku and Oil
Rocks are left out, because films are common there, and so are the pieces in which a look at the
finds showed something that could be oil. Everything else counts as "no oil".

It needs the Copernicus login of the backend (see docs/deploy-railway.md) and about 120 units for each image.
"""

from __future__ import annotations

import csv
import sys
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Tuple

import numpy as np
import rasterio
from rasterio.warp import transform

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "KazakhAI_ML_Gemini"))
from src.detection.detector import halve  # noqa: E402

LIST = HERE.parent / "sets" / "radar-ordinary.csv"
SIDE = 256                          # pixels of 80 m, 20 km, as the public images
LEAST_SEA = 0.4
OILY = (49.3, 39.3, 51.9, 41.2)     # west, south, east, north: around Baku and Oil Rocks


def pieces(path: Path) -> Iterator[Tuple[int, int, np.ndarray]]:
    """Row, column and the brightness in dB (VV and VH, NaN without data) of each piece with enough sea."""
    with rasterio.open(path) as file:
        bands = [halve(file.read(band)) for band in (1, 2)]
        place = file.transform
    db = np.stack([np.where(known, 10 * np.log10(np.maximum(power, 1e-6)), np.nan) for power, known in bands])
    for row in range(0, db.shape[1] - SIDE + 1, SIDE):
        for column in range(0, db.shape[2] - SIDE + 1, SIDE):
            piece = db[:, row:row + SIDE, column:column + SIDE]
            x, y = place @ (2 * (column + SIDE / 2), 2 * (row + SIDE / 2))
            (lon,), (lat,) = transform("EPSG:32639", "EPSG:4326", [x], [y])
            if np.isfinite(piece).all(axis=0).mean() >= LEAST_SEA and not (OILY[0] < lon < OILY[2] and OILY[1] < lat < OILY[3]):
                yield row, column, piece.astype(np.float16)


def main(target: Path) -> None:
    from src.images.catalogue import find_images
    from src.images.radar import fetch_image
    target.mkdir(parents=True, exist_ok=True)
    with LIST.open(encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    kept = []
    for row in rows:
        path = target / f"{row['image']}.tif"
        if not path.exists():
            taken = datetime.strptime(row["image"].split("_")[4], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
            found = find_images(taken - timedelta(minutes=1), taken + timedelta(minutes=1)).images
            fetch_image(asdict(next(image for image in found if image.image_id == row["image"])), path)
            print(row["image"], flush=True)
        left_out = set(row["left_out"].split())             # such as 256-1024: row and column
        kept += [piece for top, left, piece in pieces(path) if f"{top}-{left}" not in left_out]
    np.save(target / "pieces.npy", np.stack(kept))
    print(len(kept), "pieces")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
