"""The radar images for training at 80 m, with the published outlines of oil and the list each one belongs to."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import NamedTuple, Tuple

import numpy as np

SETS = Path(__file__).resolve().parents[1] / "sets" / "radar.csv"
KINDS = ("oil", "lookalike", "plain")
KM2 = 0.08 ** 2
SMALLEST_KM2 = 1.0          # the backend reports nothing smaller, so smaller oil is neither right nor wrong


class Images(NamedTuple):
    db: np.ndarray          # image, VV and VH, row, column. NaN is filled with the middle value of the image
    oil: np.ndarray         # image, row, column
    known: np.ndarray       # where the image has data
    kinds: np.ndarray
    lists: np.ndarray       # learn, tune or exam
    names: np.ndarray


def square(db: np.ndarray, side: int = 512) -> np.ndarray:
    """A few published images are higher or lower than the others. They are cut, or filled with no data."""
    result = np.full((len(db), side, side), np.nan, db.dtype)
    part = db[:, :side, :side]
    result[:, :part.shape[1], :part.shape[2]] = part
    return result


def halve(db: np.ndarray) -> np.ndarray:
    """The mean power of 2 by 2 pixels. The archive has VH first."""
    power = 10 ** (db[::-1].astype(np.float32) / 10)
    known = np.isfinite(power)
    shape = 2, db.shape[1] // 2, 2, db.shape[2] // 2, 2
    count = known.reshape(shape).sum((2, 4))
    total = np.where(known, power, 0).reshape(shape).sum((2, 4))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(count >= 2, 10 * np.log10(np.maximum(total, 1e-9) / count), np.nan)


def read(folder: Path, masks: Path) -> Images:
    """What fetch_radar.py wrote, for all images of sets/radar.csv. It is kept for the next time."""
    kept = folder / "images-80m.npz"
    if not kept.exists():
        import rasterio
        with SETS.open(encoding="utf-8") as file:
            rows = list(csv.DictReader(file))
        db, oil = np.empty((len(rows), 2, 256, 256), np.float16), np.zeros((len(rows), 256, 256), bool)
        for number, row in enumerate(rows):
            with np.load(folder / row["kind"] / f"{row['name']}.npz", allow_pickle=False) as image:
                db[number] = halve(square(image["image"]))
            if row["kind"] == "oil":
                with rasterio.open(masks / f"{row['name']}.tif") as file:
                    oil[number] = file.read(1).reshape(256, 8, 256, 8).mean((1, 3)) >= 0.5
        np.savez(kept, db=db, oil=oil, **{name: np.array([row[name[:-1]] for row in rows]) for name in ("kinds", "lists", "names")})
    stored = np.load(kept, allow_pickle=False)
    db, known = filled(stored["db"])
    return Images(db, stored["oil"] & known, known, *(stored[name] for name in ("kinds", "lists", "names")))


def filled(db: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """The images with the middle value where they have no data, and where they have data."""
    known = np.isfinite(db).all(axis=1)
    for number in np.flatnonzero(~known.all(axis=(1, 2))):
        for band in db[number]:
            band[~np.isfinite(band)] = np.nanmedian(band.astype(np.float32)) if np.isfinite(band).any() else -22
    return db, known


def with_ordinary(images: Images, folder: Path) -> Images:
    """Together with the pieces of ordinary Caspian images that ordinary.py wrote. They have no oil and are learned from."""
    db, known = filled(np.load(folder / "pieces.npy"))
    count = len(db)
    return Images(np.concatenate([images.db, db]), np.concatenate([images.oil, np.zeros_like(known)]), np.concatenate([images.known, known]),
                  *(np.concatenate([old, np.full(count, name)]) for old, name in ((images.kinds, "ordinary"), (images.lists, "learn"), (images.names, "caspian"))))
