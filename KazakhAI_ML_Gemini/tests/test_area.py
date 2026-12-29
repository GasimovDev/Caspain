import numpy as np
import pytest
from rasterio.warp import transform

from src.area.area import GRID_M, near_shore, sea_mask, sea_part, watched_area

SEA = {"10 km off Aktau": (51.03, 43.60), "ferry route": (50.90, 41.90), "Kashagan": (51.90, 46.35),
       "where the northern and middle parts meet": (50.05, 44.61), "south of Oil Rocks": (50.85, 40.16),
       "between Oil Rocks and the route": (50.70, 40.30)}
NOT_SEA = {"Aktau port": (51.21, 43.60), "Baku": (49.87, 40.40), "Buzachi": (51.80, 45.00),
           "Black Sea": (35.00, 43.00), "Iranian waters": (51.00, 37.50)}

def is_sea(lon, lat):
    (x,), (y,) = transform("EPSG:4326", "EPSG:32639", [lon], [lat])
    left, bottom = x // GRID_M * GRID_M, y // GRID_M * GRID_M
    return bool(sea_mask((left, bottom, left + GRID_M, bottom + GRID_M))[0, 0])

def box(west, south, east, north):
    return {"type": "Polygon", "coordinates": [[[west, south], [east, south], [east, north],
                                                [west, north], [west, south]]]}

@pytest.mark.parametrize("place", SEA)
def test_known_sea_is_watched(place):
    assert is_sea(*SEA[place])

@pytest.mark.parametrize("place", NOT_SEA)
def test_land_harbours_and_other_seas_are_not(place):
    assert not is_sea(*NOT_SEA[place])

def test_size_of_the_watched_area():
    part = sea_part(box(45, 35, 57, 50))
    assert 110_000 < part.area_km2 < 125_000

def test_outline_is_longitude_and_latitude():
    outline = watched_area()
    points = np.vstack([np.array(ring) for polygon in outline["coordinates"] for ring in polygon])
    assert outline["type"] == "MultiPolygon"
    assert points[:, 0].min() > 48 and points[:, 0].max() < 54.5
    assert points[:, 1].min() > 39 and points[:, 1].max() < 48

def test_part_of_the_sea_under_an_image():
    part = sea_part(box(50.5, 42.0, 51.0, 42.5))      # open sea, about 41 x 56 km
    left, bottom, right, top = part.bounds
    assert 2_200 < part.area_km2 < 2_400
    assert all(edge % GRID_M == 0 for edge in part.bounds)
    assert 41_000 < right - left < 50_000 and 55_000 < top - bottom < 64_000
    mask = sea_mask(part.bounds)
    assert mask.shape == ((top - bottom) / GRID_M, (right - left) / GRID_M) and mask.dtype == bool

def test_image_without_enough_watched_sea_is_none():
    assert sea_part(box(34, 42, 36, 44)) is None        # Black Sea
    assert sea_part(box(54, 43, 55, 44)) is None        # Mangystau, land
    assert sea_part(box(50.90, 42.00, 50.94, 42.04)) is None   # 15 km2 of open sea

def test_multipolygon_footprints_work():
    one = sea_part(box(50.5, 42.0, 51.0, 42.5))
    same = sea_part({"type": "MultiPolygon", "coordinates": [box(50.5, 42.0, 51.0, 42.5)["coordinates"]]})
    assert same == one

def test_long_edges_follow_the_parallel():
    # In metres the 43rd parallel is a curve. A straight line would cut off 4 km of sea at 51 E.
    (_,), (y,) = transform("EPSG:4326", "EPSG:32639", [51.0], [43.0])
    assert abs(sea_part(box(48, 43, 54, 43.5)).bounds[1] - (y - 2000)) < 200


def shore_at(lon, lat):
    """Whether the zone covers a place, and the zone within 4 km of it."""
    (x,), (y,) = transform("EPSG:4326", "EPSG:32639", [lon], [lat])
    left, bottom = round(x / 80) * 80 - 4000, round(y / 80) * 80 - 4000
    zone = near_shore((left, bottom, left + 8000, bottom + 8000), 80)
    assert zone.shape == (100, 100) and zone.dtype == bool
    return zone[50, 50], zone


def test_sea_near_the_shore_is_marked():
    # On this parallel the shore of Aktau is at 51.139 E. A degree is 81 km.
    assert shore_at(51.120, 43.65)[0] and shore_at(51.105, 43.65)[0] and not shore_at(51.095, 43.65)[0]


@pytest.mark.parametrize("place", [(50.088, 40.098), (52.609, 45.989), (50.90, 41.90), (49.02, 45.20)],
                         ids=["platform", "small island", "edge of the ferry route", "western edge"])
def test_platforms_and_edges_in_open_sea_are_not_a_shore(place):
    assert not shore_at(*place)[1].any()


def test_the_shore_zone_covers_an_image_with_an_odd_number_of_pixels():
    assert near_shore((500000, 4700000, 500000 + 41 * 40, 4700000 + 31 * 40), 80).shape == (15, 20)


def test_platforms_of_oil_rocks_are_not_a_shore():
    (x,), (y,) = transform("EPSG:4326", "EPSG:32639", [50.85], [40.25])
    left, bottom = x // 80 * 80 - 8000, y // 80 * 80 - 8000
    around = (left, bottom, left + 16000, bottom + 16000)
    assert sea_mask(around).mean() > 0.5
    assert not near_shore(around, 80).any()

def test_an_image_of_only_oil_rocks_is_accepted():
    assert sea_part(box(50.75, 40.15, 50.95, 40.32)).area_km2 > 200
