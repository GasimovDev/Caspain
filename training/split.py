"""
Who learns from which image: three lists that never share a place.

    python split.py <folder with the shrunk radar images>

writes sets/radar.csv. An AI that is tested on a place it has learned can know that place by
heart and look better than it is. So radar images that lie within APART_KM of each other,
directly or over a chain of others, always go into the same list. The colour images (MADOS)
come with their own lists, which are used unchanged.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

KINDS = ("oil", "lookalike", "plain")
LISTS = {"learn": 0.7, "tune": 0.1, "exam": 0.2}
APART_KM = 20.0
EARTH_KM = 6371.0


def groups(places: Sequence[Tuple[float, float]], apart_km: float = APART_KM) -> np.ndarray:
    """The number of the group of each place (longitude, latitude)."""
    lon, lat = np.radians(np.asarray(places, dtype=float)).T
    points = EARTH_KM * np.column_stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])
    pairs = cKDTree(points).query_pairs(apart_km, output_type="ndarray")
    links = coo_matrix((np.ones(len(pairs)), pairs.T.reshape(2, -1)), shape=(len(points), len(points)))
    return connected_components(links, directed=False)[1]


def share_out(group: np.ndarray, kind: Sequence[str]) -> List[str]:
    """A list for each image. Whole groups, the largest first, go where the most is missing of
    what they bring, so each list gets its share of every kind."""
    kind = np.asarray(kind)
    names = list(LISTS)
    wanted = np.array([[share * (kind == k).sum() for k in KINDS] for share in LISTS.values()])
    have = np.zeros_like(wanted)
    result = np.empty(len(kind), dtype=object)
    sizes = np.bincount(group)
    for number in np.argsort(-sizes, kind="stable"):
        brings = np.array([((group == number) & (kind == k)).sum() for k in KINDS])
        missing = (wanted - have) / np.maximum(wanted, 1)
        best = int(np.argmax((missing * brings).sum(axis=1)))
        have[best] += brings
        result[group == number] = names[best]
    return result.tolist()


def centre(place: np.ndarray, crs: str) -> Tuple[float, float]:
    """Longitude and latitude of the middle of an image of 2048 by 2048 pixels."""
    from rasterio.warp import transform
    x = place[2] + place[0] * 1024 + place[1] * 1024
    y = place[5] + place[3] * 1024 + place[4] * 1024
    (lon,), (lat,) = transform(crs, "EPSG:4326", [x], [y])
    return round(lon, 4), round(lat, 4)


def main(folder: Path) -> None:
    rows: List[Dict[str, object]] = []
    for kind in KINDS:
        for file in sorted((folder / kind).glob("*.npz")):
            with np.load(file, allow_pickle=False) as image:
                lon, lat = centre(image["place"], str(image["crs"]))
            rows.append({"kind": kind, "name": file.stem, "lon": lon, "lat": lat})
    group = groups([(row["lon"], row["lat"]) for row in rows])
    for row, number, name in zip(rows, group, share_out(group, [row["kind"] for row in rows])):
        row.update(group=int(number), list=name)
    target = Path(__file__).parent / "sets" / "radar.csv"
    target.parent.mkdir(exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, ["kind", "name", "lon", "lat", "group", "list"])
        writer.writeheader()
        writer.writerows(rows)
    for name in LISTS:
        print(name, {kind: sum(row["list"] == name and row["kind"] == kind for row in rows) for kind in KINDS})


if __name__ == "__main__":
    main(Path(sys.argv[1]))
