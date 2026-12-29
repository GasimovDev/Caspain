"""Tests for the places and the shore that oil could reach, and when."""

from datetime import datetime, timezone

import numpy as np
import pytest

from src.forecasting.coast import CELL_M, DRY_SEABED, LEFT, SEA, TOP, Coast, whole_coast
from src.forecasting.drift import FRAMES, ZONES, Drift, drift
from src.forecasting.reach import places, reach, zones
from test_drift import START, all_sea, at, square, wind

RUNS, PARTICLES = 200, 100
SOMEWHERE = LEFT + 300 * CELL_M + 100, TOP - 1000 * CELL_M - 100


def result(landed_hour=None, x=SOMEWHERE[0], y=SOMEWHERE[1], zone_hours=None, ashore=0):
    """A drift in which oil only lands, at the given hours and places."""
    size = (RUNS, PARTICLES)
    landed = np.full(size, np.inf) if landed_hour is None else np.broadcast_to(landed_hour, size)
    return Drift(datetime(2026, 12, 28, tzinfo=timezone.utc), FRAMES,
                 np.broadcast_to(x, (len(FRAMES), *size)), np.broadcast_to(y, (len(FRAMES), *size)), landed,
                 np.full((ZONES, *size), np.inf) if zone_hours is None else zone_hours,
                 np.full(ashore, SOMEWHERE[0]), np.full(ashore, SOMEWHERE[1]))


def by_run(hours):
    """Every particle of a run lands at the hour of that run."""
    return np.repeat(np.array(hours, float)[:, None], PARTICLES, axis=1)


def test_the_chance_is_the_share_of_the_runs():
    hours = np.full(RUNS, np.inf)
    hours[:30], hours[30:60], hours[60:100] = 10, 40, 100
    answer = reach(result(by_run(hours)), all_sea())
    (stretch,) = answer.shore
    assert stretch["chance"] == {24: 0.15, 48: 0.3, 72: 0.3, 168: 0.5}
    assert stretch["first_hour"] == answer.hours_to_coast == 10


def test_the_first_hour_is_when_a_tenth_of_the_runs_arrived():
    hours = np.full(RUNS, np.inf)
    hours[:19], hours[19:40] = 5, 33
    assert reach(result(by_run(hours)), all_sea()).hours_to_coast == 33
    hours[19:] = np.inf
    answer = reach(result(by_run(hours)), all_sea())
    assert answer.hours_to_coast is None and answer.shore[0]["first_hour"] is None and answer.shore[0]["chance"][24] == 0.1


def test_one_drop_in_a_hundred_is_not_an_arrival():
    landed = np.full((RUNS, PARTICLES), np.inf)
    landed[:, 0] = 5
    assert reach(result(landed), all_sea()).hours_to_coast is None
    landed[:, 1] = 9
    assert reach(result(landed), all_sea()).hours_to_coast == 9


def test_unlikely_shores_are_left_out():
    hours = np.full(RUNS, np.inf)
    hours[:9] = 5
    assert reach(result(by_run(hours)), all_sea()).shore == []


def test_the_shore_is_cut_into_stretches_of_5_km():
    x = np.where(np.arange(PARTICLES) < 50, SOMEWHERE[0], SOMEWHERE[0] + 12_000)
    answer = reach(result(by_run(np.full(RUNS, 5)), x=x), all_sea())
    assert len(answer.shore) == 2 and all(stretch["chance"][24] == 1 for stretch in answer.shore)
    assert abs(answer.shore[0]["longitude"] - answer.shore[1]["longitude"]) == pytest.approx(0.147, abs=0.005)


def test_dry_seabed_is_named():
    kinds = np.full((2440, 1400), SEA, np.uint8)
    kinds[1000, 300] = DRY_SEABED
    landed = by_run(np.full(RUNS, 5))
    assert [one["dry_seabed"] for one in reach(result(landed), Coast(kinds)).shore] == [True]
    kinds[1000, 300] = 0
    assert [one["dry_seabed"] for one in reach(result(landed), Coast(kinds)).shore] == [False]


def test_oil_that_touches_the_shore_is_there_at_hour_0():
    answer = reach(result(ashore=30), all_sea())
    assert answer.hours_to_coast == 0 and answer.km_to_coast == 0
    assert answer.shore[0]["first_hour"] == 0 and answer.shore[0]["chance"] == {24: 1, 48: 1, 72: 1, 168: 1}


def test_wind_towards_the_land_brings_the_oil_to_the_nearest_shore():
    moved = drift([square(*at(51.05, 43.60), 2000)], START, wind(east=8), whole_coast(), 1, zones=zones())
    answer = reach(moved, whole_coast())
    best = max(answer.shore, key=lambda stretch: stretch["chance"][24])
    assert best["chance"][24] > 0.3 and abs(best["latitude"] - 43.55) < 0.12 and 51.1 < best["longitude"] < 51.4
    assert 0 < answer.hours_to_coast < 24 and 5 < answer.km_to_coast < 15
    aktau = next(place for place in answer.places if place["id"] == "PORT_AKTAU")
    assert aktau["name"] == "Port of Aktau" and aktau["kind"] == "port" and aktau["chance"][24] > 0.4
    assert answer.hours_to_place == min(place["first_hour"] for place in answer.places if place["first_hour"] is not None)


def test_a_slick_in_a_protected_area_is_there_at_hour_0():
    moved = drift([square(*at(50.8, 45.9), 5000)], START, wind(), whole_coast(), 1, zones=zones())
    answer = reach(moved, whole_coast())
    area = next(place for place in answer.places if place["id"] == "AREA_NORTH_CASPIAN")
    assert area["first_hour"] == 0 and area["chance"][24] == 1 and area["kind"] == "protected_area"
    assert answer.hours_to_place == 0 and answer.in_protected_area


def test_oil_in_the_middle_of_the_sea_reaches_nothing():
    answer = reach(result(), all_sea())
    assert (answer.shore, answer.places, answer.hours_to_coast, answer.hours_to_place) == ([], [], None, None)
    assert not answer.in_protected_area


def test_the_places():
    known = places()
    assert len({place["id"] for place in known}) == len(known) <= ZONES
    assert {place["kind"] for place in known} == {"port", "terminal", "platform", "water_intake", "protected_area"}
    assert all(place["name"] and place["country"] and place["source"] for place in known)
    sea = whole_coast().kinds == SEA
    for number, place in enumerate(known):
        assert (sea & (zones() >> np.uint64(number) & np.uint64(1) == 1)).any(), place["id"]
