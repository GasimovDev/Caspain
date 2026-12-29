"""Where the Caspian, its shore and its dry seabed are. tools/build_coast.py made the map."""

from __future__ import annotations

from functools import cached_property, lru_cache
from pathlib import Path
from typing import Optional, Tuple

import numpy as np
import rasterio
from scipy import ndimage

FILE = Path(__file__).with_name("coast.tif")
LAND, SEA, DRY_SEABED = 0, 1, 2
LEFT, TOP, CELL_M = 140_000, 5_250_000, 500      # EPSG:32639


class Coast:
    """Squares of 500 m: land, sea or dry seabed. Places are in metres, EPSG:32639."""

    def __init__(self, kinds: np.ndarray):
        self.kinds = kinds

    def squares(self, x: np.ndarray, y: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """The row and the column of each place."""
        return np.floor((TOP - y) / CELL_M).astype(int), np.floor((x - LEFT) / CELL_M).astype(int)

    def kind_at(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """LAND, SEA or DRY_SEABED. All outside the map is land."""
        return self._read(self.kinds, x, y, LAND)

    def km_to_land(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """How far the nearest square is that is not sea."""
        return self._read(self._km_to_land, x, y, 0)

    def nearest_sea(self, x: float, y: float, within_m: float) -> Optional[Tuple[float, float]]:
        """The place itself when it is at sea, else the middle of the nearest square of sea."""
        row, column = (int(value) for value in self.squares(np.float64(x), np.float64(y)))
        if self.kind_at(np.array([x]), np.array([y]))[0] == SEA:
            return x, y
        reach = int(np.ceil(within_m / CELL_M))
        top, left = max(row - reach, 0), max(column - reach, 0)
        rows, columns = np.nonzero(self.kinds[top:max(row + reach + 1, 0), left:max(column + reach + 1, 0)] == SEA)
        places = np.array([LEFT + (columns + left + 0.5) * CELL_M, TOP - (rows + top + 0.5) * CELL_M])
        away = np.hypot(places[0] - x, places[1] - y)
        if not len(away) or away.min() > within_m:
            return None
        return float(places[0, away.argmin()]), float(places[1, away.argmin()])

    def _read(self, values: np.ndarray, x: np.ndarray, y: np.ndarray, outside: float) -> np.ndarray:
        rows, columns = self.squares(x, y)
        inside = (rows >= 0) & (rows < values.shape[0]) & (columns >= 0) & (columns < values.shape[1])
        return np.where(inside, values[np.where(inside, rows, 0), np.where(inside, columns, 0)], outside)

    @cached_property
    def _km_to_land(self) -> np.ndarray:
        # The distance is between the middles of squares, so half a square is taken off.
        away = ndimage.distance_transform_edt(self.kinds == SEA) - 0.5
        return (np.maximum(away, 0) * CELL_M / 1000).astype(np.float32)


@lru_cache(maxsize=1)
def whole_coast() -> Coast:
    with rasterio.open(FILE) as file:
        if file.transform.c != LEFT or file.transform.f != TOP or file.transform.a != CELL_M:
            raise RuntimeError("coast.tif has another grid than the program expects.")
        return Coast(file.read(1))
