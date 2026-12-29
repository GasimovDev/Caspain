"""Unusual chlorophyll and mud in a daily map. The maps here are made up; the sea is a square of 100 km."""

from datetime import date, datetime, timezone

import numpy as np
import pytest

from src.detection import colour_map
from src.detection.colour_map import Normal, find_unusual
from src.images.ocean_colour import DayMap

SIDE = 200                                  # pixels of 500 m
BOUNDS = (336240.0, 4800000.0, 436240.0, 4900000.0)
QUIET = {"chlorophyll": 0.3, "mud": 0.2}    # log10: about 2 mg/m3 and 1.6 g/m3


def day_map(**places):
    """A quiet sea with other values in some places: name=(rows, columns, log10 value)."""
    layers = {name: np.full((SIDE, SIDE), value, "float32") for name, value in QUIET.items()}
    rng = np.random.default_rng(3)
    for layer in layers.values():
        layer += rng.normal(0, 0.05, layer.shape).astype("float32")
    for name, changes in places.items():
        for rows, columns, value in changes:
            layers[name][rows, columns] = value
    return DayMap(date(2026, 7, 15), datetime(2026, 7, 15, 7, tzinfo=timezone.utc), layers["chlorophyll"], layers["mud"],
                  BOUNDS, 500, 4.0)


def look(found, spread=0.15, sea=None, level=QUIET):
    small = (SIDE // 5, SIDE // 5)
    normal = Normal(*(np.full(small, value, "float32") for value in (level["chlorophyll"], spread, level["mud"], spread)))
    return find_unusual(found, normal, np.ones((SIDE, SIDE), bool) if sea is None else sea)


BLOOM = (slice(60, 80), slice(100, 120))    # 10 by 10 km


def test_a_quiet_sea_has_no_finds():
    result = look(day_map())
    assert result.finds == [] and result.seen_share > 0.95


def test_a_bloom_is_found_where_it_is():
    result = look(day_map(chlorophyll=[(*BLOOM, 1.5)]))
    (find,) = result.finds
    assert find.kind == "algae"
    assert find.area_km2 == pytest.approx(100, rel=0.1)
    assert find.centre == pytest.approx((BOUNDS[0] + 110 * 500, BOUNDS[3] - 70 * 500), abs=600)
    assert find.level == pytest.approx(10 ** 1.5, rel=0.05)
    assert find.times_normal == pytest.approx(10 ** 1.2, rel=0.1)


def test_mud_is_not_called_algae():
    """A plume of mud also raises the chlorophyll a little."""
    (find,) = look(day_map(mud=[(*BLOOM, 1.7)], chlorophyll=[(*BLOOM, 0.9)])).finds
    assert find.kind == "muddy_water" and find.level == pytest.approx(10 ** 1.7, rel=0.05)


def test_what_is_usual_here_is_no_find():
    usual = {"chlorophyll": 1.4, "mud": 1.7}
    found = day_map(chlorophyll=[(slice(None), slice(None), 1.5)], mud=[(slice(None), slice(None), 1.75)])
    assert look(found, level=usual).finds == []


def test_where_values_change_much_only_more_counts():
    assert look(day_map(chlorophyll=[(*BLOOM, 1.2)]), spread=0.1).finds
    assert look(day_map(chlorophyll=[(*BLOOM, 1.2)]), spread=0.6).finds == []


def test_a_small_place_is_no_find():
    small = (slice(60, 67), slice(100, 107))        # 12 km2
    assert look(day_map(chlorophyll=[(*small, 1.8)])).finds == []


def test_the_rim_of_a_cloud_is_no_find():
    """Beside clouds the measurement is wrong, often in long rows of pixels."""
    cloud = (slice(50, 90), slice(80, 160))
    rim = [(slice(47, 50), slice(80, 160), 1.9), (slice(90, 93), slice(80, 160), 1.9)]
    result = look(day_map(chlorophyll=[*rim, (*cloud, np.nan)], mud=[(*cloud, np.nan)]))
    assert result.finds == []
    assert result.seen_share == pytest.approx(1 - 46 * 86 / SIDE ** 2, abs=0.01)


def test_scattered_high_pixels_are_no_find():
    found = day_map()
    dots = np.random.default_rng(5).random((SIDE, SIDE)) < 0.1
    found.chlorophyll[dots] = 1.9
    assert look(found).finds == []


def test_sea_that_is_not_watched_is_not_looked_at():
    sea = np.ones((SIDE, SIDE), bool)
    sea[:, 90:] = False
    assert look(day_map(chlorophyll=[(*BLOOM, 1.5)]), sea=sea).finds == []


def test_a_place_without_a_normal_is_not_judged():
    found = day_map(chlorophyll=[(*BLOOM, 1.5)])
    unknown = Normal(*(np.full((40, 40), np.nan, "float32") for _ in range(4)))
    result = find_unusual(found, unknown, np.ones((SIDE, SIDE), bool))
    assert result.finds == [] and result.seen_share == 0


def test_every_month_has_a_normal_and_the_north_is_muddier_than_the_middle():
    sea = colour_map.watched_sea()
    for month in range(1, 13):
        normal = colour_map.normal_of(month)
        assert all(layer.shape == normal.chlorophyll.shape for layer in (normal.mud, normal.mud_spread))
    july = colour_map.normal_of(7)
    rows = july.mud.shape[0]
    assert np.nanmedian(july.mud[:rows // 5]) > np.nanmedian(july.mud[rows // 2:rows * 4 // 5]) + 0.5
    assert 100_000 < sea.sum() * 0.25 < 115_000
