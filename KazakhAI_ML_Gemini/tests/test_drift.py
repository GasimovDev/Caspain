"""Tests for the drift of oil: cases that can be worked out by hand, and shores that oil must not cross."""

import dataclasses
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import transform, transform_geom

from src.forecasting import wind as wind_module
from src.forecasting.coast import CELL_M, LAND, LEFT, SEA, TOP, Coast, whole_coast
from src.forecasting.drift import FRAMES, NoSeaNearby, drift, possible_area
from src.forecasting.settings import SETTINGS
from src.forecasting.wind import Wind

START = datetime(2026, 12, 28, 2, 43, tzinfo=timezone.utc)
STILL = {"wind_share": [0.03, 0.03], "turn_right_degrees": [0, 0], "unknown_current_ms": 0, "spread_m2_s": 0}
MIDDLE = (470_000.0, 4_640_000.0)       # of the map


def wind(east=0.0, north=0.0):
    shape = (58, (wind_module.TOP - wind_module.BOTTOM) // wind_module.GRID_M + 1,
             (wind_module.RIGHT - wind_module.LEFT) // wind_module.GRID_M + 1)
    first = START.replace(hour=0, minute=0)
    return Wind(first, np.full(shape, east), np.full(shape, north), np.zeros(shape), first)


def square(x, y, side_m):
    """A square slick around a place, as GeoJSON in longitude and latitude."""
    half = side_m / 2
    ring = [(x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half), (x - half, y - half)]
    return transform_geom("EPSG:32639", "EPSG:4326", {"type": "Polygon", "coordinates": [ring]})


def at(longitude, latitude):
    x, y = transform("EPSG:4326", "EPSG:32639", [longitude], [latitude])
    return x[0], y[0]


def all_sea():
    return Coast(np.full((2440, 1400), SEA, np.uint8))


def run(outlines, blowing, coast=None, seed=1, **changed):
    return drift(outlines, START, blowing, coast or all_sea(), seed, {**SETTINGS["drift"], **changed})


def moved_km(result, hour):
    """How far the middle of all oil went east and north."""
    frame = result.hours.index(hour)
    return (result.x[frame].mean() - result.x[0].mean()) / 1000, (result.y[frame].mean() - result.y[0].mean()) / 1000


def test_without_wind_and_current_the_middle_stays():
    result = run([square(*MIDDLE, 2000)], wind(), unknown_current_ms=0)
    assert np.hypot(*moved_km(result, 168)) < 1
    assert result.x[-1].std() > 2000            # it only gets wider: the root of 2 x 10 m²/s x 7 days is 3.5 km


def test_a_wind_of_10_metres_per_second_moves_oil_26_km_a_day():
    result = run([square(*MIDDLE, 2000)], wind(east=10), **STILL)
    assert moved_km(result, 24) == pytest.approx((25.92, 0), abs=0.01)
    assert moved_km(result, 72) == pytest.approx((77.76, 0), abs=0.03)


def test_the_turn_is_to_the_right_of_the_wind():
    result = run([square(*MIDDLE, 2000)], wind(north=10), **{**STILL, "turn_right_degrees": [90, 90]})
    assert moved_km(result, 24) == pytest.approx((25.92, 0), abs=0.01)


def test_the_runs_differ_by_the_unknown_current():
    result = run([square(*MIDDLE, 2000)], wind(), **{**STILL, "unknown_current_ms": 0.1})
    east = (result.x[result.hours.index(24)] - result.x[0]).mean(axis=1) / 1000
    assert east.std() == pytest.approx(8.64, rel=0.15)
    assert np.ptp(result.x[4] - result.x[0], axis=1).max() < 1          # one run has one current


def test_the_same_seed_gives_the_same_answer():
    one, same, other = (run([square(*MIDDLE, 2000)], wind(5, 3), seed=seed) for seed in (7, 7, 8))
    assert np.array_equal(one.x, same.x) and np.array_equal(one.y, same.y)
    assert not np.array_equal(one.x, other.x)


def test_the_frames():
    result = run([square(*MIDDLE, 2000)], wind(5, 3))
    assert result.hours == FRAMES == (0, 6, 12, 18, 24, 30, 36, 42, 48, 54, 60, 66, 72, 96, 120, 144, 168)
    assert result.x.shape == result.y.shape == (17, 200, 100)


@pytest.mark.parametrize("side_m", [40, 700, 30_000])
def test_the_oil_starts_inside_the_outline(side_m):
    result = run([square(*MIDDLE, side_m)], wind())
    assert np.abs(result.x[0] - MIDDLE[0]).max() <= side_m / 2 + 20 and np.abs(result.y[0] - MIDDLE[1]).max() <= side_m / 2 + 20
    assert result.x[0].std() > side_m / 5
    assert (result.x[0] == result.x[0][0]).all()        # each run starts with the same places


def test_two_pieces_share_the_oil_by_their_size():
    result = run([square(*MIDDLE, 4000), square(MIDDLE[0] + 50_000, MIDDLE[1], 2000)], wind())
    assert (result.x[0][0] > MIDDLE[0] + 25_000).mean() == pytest.approx(0.2, abs=0.12)


def test_nothing_jumps_over_a_spit_of_one_square():
    kinds = np.full((2440, 1400), SEA, np.uint8)
    kinds[:, 700] = LAND
    left = LEFT + 700 * CELL_M
    result = run([square(left - 20_000, MIDDLE[1], 2000)], wind(east=35), Coast(kinds))
    assert result.landed.all(axis=None) and result.x[-1].min() >= left and result.x[-1].max() < left + CELL_M
    assert result.landed_hour.min() > 3
    stopped = result.landed_hour <= 24
    assert np.array_equal(result.x[4][stopped], result.x[-1][stopped])


@pytest.mark.parametrize("longitude, latitude, inland, shore", [
    (49.85, 40.80, lambda x: x < 50.2, 40.45),      # Absheron
    (50.75, 44.85, lambda x: x > 50.4, 44.45)])     # Tupkaragan
def test_no_oil_crosses_a_peninsula(longitude, latitude, inland, shore):
    result = run([square(*at(longitude, latitude), 5000)], wind(north=-12), whole_coast())
    x, y = (np.array(v) for v in transform("EPSG:32639", "EPSG:4326", result.x[-1].ravel(), result.y[-1].ravel()))
    assert result.landed.mean() > 0.9
    assert y[inland(x)].min() > shore


def test_a_slick_that_touches_the_shore_starts_from_the_sea_beside_it():
    kinds = np.full((2440, 1400), SEA, np.uint8)
    kinds[:, 700:] = LAND
    shore = LEFT + 700 * CELL_M
    result = run([square(shore, MIDDLE[1], 2000)], wind(), Coast(kinds), **STILL)
    assert result.x[0].max() < shore and not result.landed.any()
    assert len(result.ashore_x) == pytest.approx(50, abs=20) and result.ashore_x.min() >= shore
    assert run([square(shore - 9000, MIDDLE[1], 2000)], wind(), Coast(kinds)).ashore_x.size == 0


def test_a_slick_far_from_the_sea_has_no_drift():
    kinds = np.full((2440, 1400), LAND, np.uint8)
    kinds[:, :600] = SEA
    with pytest.raises(NoSeaNearby):
        run([square(LEFT + 610 * CELL_M, MIDDLE[1], 1000)], wind(), Coast(kinds))


def test_when_the_oil_first_reaches_a_zone():
    zones = np.zeros((2440, 1400), np.uint64)
    column = int((MIDDLE[0] - LEFT) // CELL_M)
    zones[:, column + 40:] |= np.uint64(1)          # 20 km to the east
    zones[:, :column + 10] |= np.uint64(1 << 63)    # around the slick
    result = drift([square(*MIDDLE, 1000)], START, wind(east=10), all_sea(), 1, {**SETTINGS["drift"], **STILL}, zones)
    assert result.zone_hours.shape == (64, 200, 100)
    assert np.median(result.zone_hours[0]) == pytest.approx(20 / 1.08, abs=0.6)
    assert (result.zone_hours[63] == 0).all() and np.isinf(result.zone_hours[5]).all()


def cells_inside(shape, coast):
    return rasterize([transform_geom("EPSG:4326", "EPSG:32639", shape)], out_shape=coast.kinds.shape,
                     transform=from_origin(LEFT, TOP, CELL_M, CELL_M)).astype(bool)


def test_the_possible_area_holds_the_oil_and_no_land():
    coast = whole_coast()
    result = run([square(*at(51.05, 43.55), 5000)], wind(east=2, north=3), coast)
    likely, possible = (cells_inside(possible_area(result, 24, share, coast).outline, coast) for share in (0.5, 0.9))
    assert 0 < likely.sum() < possible.sum() and (possible | ~likely).mean() > 0.999
    frame = result.hours.index(24)
    rows, columns = coast.squares(result.x[frame], result.y[frame])
    landed = result.landed_by(24)
    assert 0.1 < landed.mean() < 0.5 and 0.87 < possible[rows, columns][~landed].mean() < 1
    assert 0.47 < likely[rows, columns][~landed].mean() < possible[rows, columns][~landed].mean()
    assert (coast.kinds[possible] == SEA).mean() > 0.95


def wall_in_the_east():
    kinds = np.full((2440, 1400), SEA, np.uint8)
    kinds[:, 720:] = LAND
    return Coast(kinds)


def test_only_oil_that_still_floats_makes_the_areas():
    coast = wall_in_the_east()
    result = run([square(LEFT + 700 * CELL_M, MIDDLE[1], 1000)], wind(), coast)
    assert 0.3 < result.landed_by(168).mean() < 0.6
    far = result.x.copy()
    far[-1][result.landed] -= 200_000                   # where the oil on land lies makes no difference
    moved = dataclasses.replace(result, x=far)
    for share in (0.5, 0.9):
        assert possible_area(moved, 168, share, coast) == possible_area(result, 168, share, coast)


def test_there_is_no_likely_area_when_most_oil_is_on_land():
    coast = wall_in_the_east()
    result = run([square(LEFT + 715 * CELL_M, MIDDLE[1], 1000)], wind(east=2), coast)
    assert 0.6 < result.landed_by(168).mean() < 0.9
    assert possible_area(result, 168, 0.5, coast).outline is None
    assert possible_area(result, 168, 0.9, coast).km2 > 100


def test_there_is_no_area_when_all_oil_is_on_land():
    coast = wall_in_the_east()
    result = run([square(LEFT + 700 * CELL_M, MIDDLE[1], 1000)], wind(east=20), coast)
    area = possible_area(result, 168, 0.9, coast)
    assert result.landed.all() and area.outline is None and area.km2 == 0
