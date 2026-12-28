from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
import requests
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import transform

from src.detection import conditions
from src.detection.conditions import ConditionsError, WeatherNotReady, conditions_at

# A real answer: NOAA's run of 28 December 2026, 00 UTC, hour 3, cut to the Caspian.
DATA = Path(__file__).parent / "data"
REAL = (DATA / "gfs_20261228_00_f003_caspian.grib2").read_bytes()
INDEX = (DATA / "gfs_20261228_00_f003_caspian.idx").read_text()
MORNING = datetime(2026, 12, 28, 2, 41, 44, tzinfo=timezone.utc)
FIELDS = ["UGRD:10 m above ground", "VGRD:10 m above ground", "LAND:surface", "ICEC:surface"]

class Answer:
    def __init__(self, status, content=b""):
        self.status_code, self.content, self.text = status, content, content.decode("latin-1")
        self.closed = False
    def close(self):
        self.closed = True

class Noaa:
    """Stands in for NOAA's file store. `ready` names the files that exist, or None for all."""
    def __init__(self, ready=None, index=INDEX, content=REAL, problem=None, status=206):
        self.ready, self.index, self.content, self.problem, self.status = ready, index, content, problem, status
        self.asked, self.answers = [], []
    def get(self, url, **options):
        self.answers.append(self.answer(url, **options))
        return self.answers[-1]
    def answer(self, url, headers=None, timeout=None, stream=False):
        name = url.removeprefix("https://noaa-gfs-bdp-pds.s3.amazonaws.com/")
        self.asked.append(name)
        assert timeout and stream          # never the whole file of 500 MB by accident
        if self.problem:
            raise self.problem
        if self.ready is not None and name.removesuffix(".idx") not in self.ready:
            return Answer(404)
        if name.endswith(".idx"):
            return Answer(200, self.index.encode())
        first, last = headers["Range"].removeprefix("bytes=").split("-")
        return Answer(self.status, self.content[int(first):int(last) + 1 if last else None])

@pytest.fixture
def noaa(monkeypatch):
    def use(**options):
        service = Noaa(**options)
        monkeypatch.setattr(conditions.requests, "get", service.get)
        return service
    return use

def file_name(day, run, hour):
    return f"gfs.{day}/{run:02}/atmos/gfs.t{run:02}z.pgrb2.0p25.f{hour:03}"

def message(values, west=46.0, north=48.0):
    """One GRIB2 message on the model's grid of a quarter of a degree."""
    values = np.asarray(values, dtype="float32")
    with MemoryFile() as memory:
        with memory.open(driver="GRIB", dtype="float32", count=1, height=values.shape[0], width=values.shape[1],
                         crs="EPSG:4326", transform=from_origin(west - .125, north + .125, .25, .25)) as file:
            file.write(values, 1)
        return memory.read()

def answer_of(**fields):
    """Index and content of a file with the given fields. The others are as in a quiet summer."""
    flat = np.zeros((48, 40))
    use = {"UGRD": flat + 3, "VGRD": flat + 4, "LAND": flat, "ICEC": flat, **fields}
    lines, content = [], b""
    for number, name in enumerate(FIELDS, start=1):
        lines.append(f"{number}:{len(content)}:d=2026122800:{name}:3 hour fcst:")
        part = use[name[:4]]
        content += part if isinstance(part, bytes) else message(part)
    return {"index": "\n".join(lines) + "\n", "content": content}

def box(west, south, east, north):
    xs, ys = transform("EPSG:4326", "EPSG:32639", [west, east], [south, north])
    return (round(xs[0] / 40) * 40, round(ys[0] / 40) * 40, round(xs[1] / 40) * 40, round(ys[1] / 40) * 40)

@pytest.mark.parametrize("moment,day,run,hour", [
    ("2025-08-16T02:43:53", "20250816", 0, 3), ("2025-08-17T14:29:13", "20250817", 12, 2),
    ("2026-12-28T05:29:59", "20261228", 0, 5), ("2026-12-28T05:30:00", "20261228", 6, 0),
    ("2026-12-31T23:40:00", "20270101", 0, 0)])
def test_the_file_for_a_moment(noaa, moment, day, run, hour):
    service = noaa()
    conditions_at(datetime.fromisoformat(moment).replace(tzinfo=timezone.utc))
    assert set(name.removesuffix(".idx") for name in service.asked) == {file_name(day, run, hour)}
    assert len(service.asked) == 5     # the index and four fields, nothing else

def test_a_time_in_another_zone_is_the_same_moment(noaa):
    service = noaa()
    conditions_at(MORNING.astimezone(timezone(timedelta(hours=4))))
    assert service.asked[0] == file_name("20261228", 0, 3) + ".idx"

def test_real_answer(noaa):
    noaa()
    found = conditions_at(MORNING)
    assert found.source == "NOAA GFS, run of 2026-12-28 00:00 UTC, hour 3"
    wind, ice = found.on_grid(box(50.0, 45.5, 51.0, 46.2), 80)       # the frozen north
    assert 4 < wind.min() <= wind.max() < 9 and ice.min() > 0.8
    wind, ice = found.on_grid(box(50.0, 42.0, 51.0, 43.0), 80)       # the open sea off Aktau
    assert 8 < wind.min() <= wind.max() < 13 and ice.max() == 0

def test_speed_comes_from_both_directions(noaa):
    noaa(**answer_of())
    wind, ice = conditions_at(MORNING).on_grid(box(50, 42, 51, 43), 80)
    assert np.allclose(wind, 5) and not ice.any()

def test_grid_has_the_shape_and_place_that_was_asked_for(noaa):
    rows = np.repeat(np.arange(48.0)[:, None], 40, axis=1)          # wind grows to the south, 1 m/s per row
    noaa(**answer_of(UGRD=rows, VGRD=np.zeros((48, 40))))
    left, bottom, right, top = box(50.9, 42.0, 51.1, 43.0)
    wind, ice = conditions_at(MORNING).on_grid((left, bottom, right, top + 40), 80)
    assert wind.shape == ice.shape == (int(top + 40 - bottom) // 80, int(right - left) // 80)
    assert wind.dtype == ice.dtype == np.float32
    middle = wind[:, wind.shape[1] // 2]
    assert middle[0] == pytest.approx((48 - 43) * 4, abs=0.1) and middle[-1] == pytest.approx((48 - 42) * 4, abs=0.1)

def test_land_does_not_thin_the_ice_or_slow_the_wind(noaa):
    land = np.zeros((48, 40)); land[:, 20:] = 1                       # land east of 51 E
    noaa(**answer_of(LAND=land, UGRD=np.where(land, 0, 6.0), VGRD=np.zeros((48, 40)), ICEC=np.where(land, 0, 0.9)))
    wind, ice = conditions_at(MORNING).on_grid(box(50.0, 42, 51.2, 43), 80)
    assert np.allclose(wind, 6) and np.allclose(ice, 0.9)

def test_missing_run_falls_back_to_an_earlier_one(noaa):
    earlier = file_name("20261227", 18, 9)
    service = noaa(ready={earlier})
    assert conditions_at(MORNING).source == "NOAA GFS, run of 2026-12-27 18:00 UTC, hour 9"
    assert service.asked[:2] == [file_name("20261228", 0, 3) + ".idx", earlier + ".idx"]

def test_no_run_at_all_means_waiting(noaa):
    service = noaa(ready=set())
    with pytest.raises(WeatherNotReady, match="has no weather for 2026-12-28 03:00 UTC yet"):
        conditions_at(MORNING)
    assert service.asked == [file_name(*run) + ".idx"
                             for run in (("20261228", 0, 3), ("20261227", 18, 9), ("20261227", 12, 15))]

def test_a_file_that_is_still_being_written_is_not_used(noaa):
    earlier = file_name("20261227", 18, 9)
    service = noaa(ready={earlier, file_name("20261228", 0, 3)})
    whole = service.get
    def get(url, **options):
        answer = whole(url, **options)
        if url.endswith(file_name("20261228", 0, 3) + ".idx"):
            answer.text = "\n".join(INDEX.splitlines()[:2])
        return answer
    conditions.requests.get = get
    assert conditions_at(MORNING).source.startswith("NOAA GFS, run of 2026-12-27 18:00")

@pytest.mark.parametrize("options", [
    {"problem": requests.ConnectionError("no route to s3cret-host")}, {"problem": requests.Timeout("slow")},
    {"status": 503}])
def test_service_that_does_not_answer_means_waiting(noaa, options):
    noaa(**options)
    with pytest.raises(WeatherNotReady) as caught:
        conditions_at(MORNING)
    assert "s3cret" not in str(caught.value)

def test_the_whole_file_is_never_downloaded(noaa):
    service = noaa(status=200)          # a server that ignores the byte range would send 500 MB
    with pytest.raises(ConditionsError, match="part of a file"):
        conditions_at(MORNING)
    assert len(service.asked) == 2 and service.answers[-1].closed

@pytest.mark.parametrize("fields", [
    {"UGRD": b"GRIB not really 7777"}, {"UGRD": np.full((48, 40), 9999.0)}, {"ICEC": np.full((48, 40), 9999.0)},
    {"VGRD": message(np.zeros((10, 10)))}, {"LAND": np.ones((48, 40))}])
def test_damaged_file_gives_an_error_and_no_numbers(noaa, fields):
    noaa(**answer_of(**fields))
    with pytest.raises(ConditionsError):
        conditions_at(MORNING)

def test_place_outside_the_model_is_an_error(noaa):
    noaa()
    with pytest.raises(ConditionsError, match="does not cover"):
        conditions_at(MORNING).on_grid(box(60, 42, 61, 43), 80)
