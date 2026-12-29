"""Tests for the map of the sea, the land and the dry seabed."""

import numpy as np
import pytest
from rasterio.warp import transform

from src.forecasting.coast import CELL_M, DRY_SEABED, LAND, LEFT, SEA, TOP, Coast, whole_coast


def metres(longitude, latitude):
    x, y = transform("EPSG:4326", "EPSG:32639", [longitude], [latitude])
    return np.array(x), np.array(y)


def spot(row, column):
    """The middle of a square of the map."""
    return LEFT + (column + 0.5) * CELL_M, TOP - (row + 0.5) * CELL_M


@pytest.mark.parametrize("longitude, latitude, kind", [
    (51.05, 42.50, SEA), (51.17, 43.65, LAND), (53.145, 46.288, DRY_SEABED), (53.7, 41.3, LAND), (51.9, 47.1, LAND),
    (50.0, 37.69, SEA), (50.139, 37.861, SEA),
], ids=["open sea", "Aktau", "dry seabed in the north-east", "Kara-Bogaz-Gol", "Atyrau", "where two files of the water map meet",
        "the sun glares on the open sea"])
def test_known_places(longitude, latitude, kind):
    assert whole_coast().kind_at(*metres(longitude, latitude)) == [kind]


def test_the_map_holds_the_whole_sea():
    kinds = whole_coast().kinds
    assert not any((edge == SEA).any() for edge in (kinds[0], kinds[-1], kinds[:, 0], kinds[:, -1]))
    assert 350_000 < (kinds == SEA).sum() * (CELL_M / 1000) ** 2 < 380_000


def test_everything_outside_the_map_is_land():
    assert whole_coast().kind_at(np.array([LEFT - 1e6, LEFT + 1e7]), np.array([TOP - 1000, TOP + 1e6])).tolist() == [LAND, LAND]


def test_the_distance_to_land():
    kinds = np.full((40, 40), SEA, np.uint8)
    kinds[:, 0] = LAND
    kinds[39, 39] = DRY_SEABED
    x, y = np.transpose([spot(20, 1), spot(20, 21), spot(5, 0), spot(38, 39)])
    assert Coast(kinds).km_to_land(x, y) == pytest.approx([0.25, 10.25, 0, 0.25])      # to the edge of the first dry square


def test_the_nearest_sea():
    kinds = np.full((40, 40), LAND, np.uint8)
    kinds[:, 30:] = SEA
    coast = Coast(kinds)
    assert coast.nearest_sea(*spot(20, 26), within_m=3000) == spot(20, 30)
    assert coast.nearest_sea(*spot(20, 32), within_m=3000) == spot(20, 32)
    assert coast.nearest_sea(*spot(20, 20), within_m=3000) is None
    assert coast.nearest_sea(LEFT - 1e6, TOP, within_m=3000) is None
