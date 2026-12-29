import re
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from rasterio.warp import transform

from src.detection import conditions
from src.detection.conditions import ConditionsError, NoWind, WeatherNotReady
from src.forecasting import wind as wind_module
from src.forecasting.wind import wind_for
from test_conditions import Answer, message

START = datetime(2026, 12, 28, 2, 43, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
NAMES = ["UGRD:10 m above ground", "VGRD:10 m above ground", "LAND:surface", "ICEC:surface"]
SHAPE = (60, 52)            # 44.5 to 57.25 E, 48.5 to 33.75 N

def even(value):
    return np.full(SHAPE, float(value))

class Noaa:
    """Has every run until `newest`. `fields` says what a file holds, from its run and its hour."""
    def __init__(self, newest=None, fields=None, west=44.5):
        self.newest, self.west, self.asked, self.files = newest, west, [], {}
        self.fields = fields or (lambda run, ahead: (even(3), even(4), even(0), even(0)))

    def get(self, url, headers=None, **options):
        day, clock, ahead = re.search(r"gfs\.(\d{8})/(\d\d)/atmos/.*\.f(\d{3})", url).groups()
        run = datetime.strptime(day + clock, "%Y%m%d%H").replace(tzinfo=timezone.utc)
        if self.newest is not None and run > self.newest:
            return Answer(404)
        if (run, ahead) not in self.files:
            self.asked.append((run, int(ahead)))
            parts = [message(field, west=self.west, north=48.5) for field in self.fields(run, int(ahead))]
            starts = np.cumsum([0, *map(len, parts)])
            index = "\n".join(f"{n}:{start}:d=x:{name}:x:" for n, (start, name) in enumerate(zip(starts, NAMES), 1))
            self.files[run, ahead] = (index + "\n").encode(), b"".join(parts)
        index, content = self.files[run, ahead]
        if url.endswith(".idx"):
            return Answer(200, index)
        first, last = headers["Range"].removeprefix("bytes=").split("-")
        return Answer(206, content[int(first):int(last) + 1 if last else None])

@pytest.fixture
def noaa(monkeypatch):
    def use(**options):
        wind_module._hour.cache_clear()
        service = Noaa(**options)
        monkeypatch.setattr(conditions.requests, "get", service.get)
        return service
    yield use
    wind_module._hour.cache_clear()

def metres(longitude, latitude):
    x, y = transform("EPSG:4326", "EPSG:32639", np.atleast_1d(longitude), np.atleast_1d(latitude))
    return np.array(x), np.array(y)

def test_past_hours_come_from_their_own_run_and_future_ones_from_the_newest(noaa):
    service = noaa(newest=datetime(2026, 12, 28, 12, tzinfo=timezone.utc))
    wind = wind_for(START, 24, known_at=START + 16 * HOUR)
    day = datetime(2026, 12, 28, tzinfo=timezone.utc)
    assert sorted(service.asked) == [(day, 0), (day, 3), (day + 6 * HOUR, 0), (day + 6 * HOUR, 3),
                                     *((day + 12 * HOUR, ahead) for ahead in (0, 3, 6, 9, 12, 15))]
    assert wind.start == day and wind.newest_run == day + 12 * HOUR
    assert wind.source == "NOAA GFS, run of 2026-12-28 12:00 UTC"

def test_a_run_that_is_not_complete_is_not_used(noaa):
    noaa(newest=START - 6 * HOUR)
    assert wind_for(START, 72, known_at=START + HOUR).newest_run == datetime(2026, 12, 27, 18, tzinfo=timezone.utc)

def test_what_was_not_known_yet_is_not_used(noaa):
    service = noaa()
    wind_for(START, 72, known_at=START)
    assert max(run for run, _ in service.asked) <= START

def test_no_run_at_all_means_waiting(noaa):
    noaa(newest=START - timedelta(days=2))
    with pytest.raises(WeatherNotReady, match="has no wind up to"):
        wind_for(START, 72, known_at=START)

def test_before_the_archive_there_is_no_wind(noaa, monkeypatch):
    noaa(newest=datetime(2015, 1, 1, tzinfo=timezone.utc))
    with pytest.raises(NoWind):
        wind_for(START, 24, known_at=START + 24 * HOUR)
    monkeypatch.setattr(conditions.requests, "get", lambda *a, **b: Answer(503))
    with pytest.raises(WeatherNotReady) as busy:
        wind_for(START, 24, known_at=START + 24 * HOUR)
    assert not isinstance(busy.value, NoWind)

def test_a_past_slick_gets_the_wind_of_its_days(noaa):
    service = noaa()
    wind = wind_for(START, 72, known_at=START + timedelta(days=100))
    assert {ahead for _, ahead in service.asked} == {0, 3} and wind.newest_run <= START + 75 * HOUR

@pytest.mark.parametrize("longitude,latitude", [(47.5, 44.0), (51.0, 42.0), (54.0, 38.0)])
def test_wind_blows_in_the_right_direction_everywhere(noaa, longitude, latitude):
    noaa(fields=lambda run, ahead: (even(0), even(10), even(0), even(0)))       # to the true north
    wind = wind_for(START, 3, known_at=START)
    x, y = metres(longitude, latitude)
    east, north = wind.at(START, x, y)
    to_x, to_y = metres(longitude, latitude + 0.1)
    assert np.hypot(east, north) == pytest.approx(10, abs=0.01)
    assert np.arctan2(east, north) == pytest.approx(np.arctan2(to_x - x, to_y - y), abs=0.003)

def test_wind_between_two_hours_and_two_places(noaa):
    column = np.broadcast_to(44.5 + 0.25 * np.arange(SHAPE[1]), SHAPE)          # the wind is the longitude, 1 m/s more per 3 hours
    noaa(fields=lambda run, ahead: (column + ahead / 3 - 44, even(0), even(0), even(0)))
    wind = wind_for(datetime(2026, 12, 28, tzinfo=timezone.utc), 3, known_at=START)
    x, y = metres([51.0, 51.1], [42.0, 42.0])
    assert wind.at(datetime(2026, 12, 28, 1, 30, tzinfo=timezone.utc), x, y)[0] == pytest.approx([7.5, 7.6], abs=0.02)

def test_the_land_does_not_slow_the_wind_and_ice_is_read(noaa):
    land = even(0); land[:, 26:] = 1                                             # east of 51 E
    noaa(fields=lambda run, ahead: (np.where(land, 1, 8.0), even(0), land, np.where(land, 0, 0.5)))
    wind = wind_for(START, 3, known_at=START)
    x, y = metres(51.5, 42.0)
    assert wind.at(START, x, y)[0] == pytest.approx(8, abs=0.05) and wind.ice_at(START, x, y) == pytest.approx(0.5, abs=0.01)

def test_an_hour_that_was_not_read_is_an_error(noaa):
    noaa()
    wind = wind_for(START, 3, known_at=START)
    with pytest.raises(ValueError):
        wind.at(START + 12 * HOUR, *metres(51, 42))

def test_a_file_of_another_part_of_the_world_is_an_error(noaa):
    noaa(west=60.0)
    with pytest.raises(ConditionsError, match="does not cover"):
        wind_for(START, 3, known_at=START)

def test_the_same_hours_are_not_read_twice(noaa):
    service = noaa()
    wind_for(START, 24, known_at=START)
    before = list(service.asked)
    wind_for(START, 24, known_at=START)
    assert service.asked == before
