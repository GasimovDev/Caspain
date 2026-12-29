"""The map of one day: fetched, looked through, stored, drawn, and read again at one place. Copernicus is replaced."""

from dataclasses import replace
from datetime import date, datetime, timezone

import numpy as np
import pytest
import rasterio
from rasterio.warp import transform_geom

from src.area.area import CRS
from src.detection import day_map
from src.detection.colour_map import Normal
from src.detection.day_map import check_day, view
from src.images.ocean_colour import DayMap, MapError
from src.images.radar import ServiceError

UTC = timezone.utc
DAY = date(2026, 7, 15)
SIDE = 200                                  # pixels of 500 m
BOUNDS = (336000.0, 4800000.0, 436000.0, 4900000.0)
BLOOM = (slice(60, 80), slice(100, 120))    # 10 by 10 km
PLUME = (slice(120, 150), slice(20, 50))    # 15 by 15 km


def measured(**changes):
    chlorophyll, mud = np.full((SIDE, SIDE), 0.3, "float32"), np.full((SIDE, SIDE), 0.2, "float32")
    chlorophyll[BLOOM], mud[PLUME] = 1.5, 1.4
    red = np.where(mud >= 0.9, 0.03, 0.002)
    edge = np.where(mud >= 0.9, 0.018, 0.002) + np.where(chlorophyll >= 0.9, 0.004, 0)
    light = np.stack([red, edge, np.full(red.shape, 0.001), np.full(red.shape, 0.001)])
    found = DayMap(DAY, datetime(2026, 7, 15, 6, 41, tzinfo=UTC), chlorophyll, mud, light, BOUNDS, 500, 7.5)
    return replace(found, **changes)


@pytest.fixture
def service(monkeypatch):
    """Copernicus: tests may change what it gives. It keeps the days it was asked for."""
    class Service:
        colour = measured()
        heat = np.full((SIDE // 2, SIDE // 2), 26.0, "float32"), 1.0
        asked = []
    given = Service()
    given.asked = []

    def answer(name):
        def fetch(day):
            given.asked.append((name, day))
            found = getattr(given, name)
            if isinstance(found, Exception):
                raise found
            return found
        return fetch
    monkeypatch.setattr(day_map, "fetch_colour", answer("colour"))
    monkeypatch.setattr(day_map, "fetch_heat", answer("heat"))
    monkeypatch.setattr(day_map, "watched_sea", lambda: np.ones((SIDE, SIDE), bool))
    monkeypatch.setattr(day_map, "near_shore", lambda: 0.05)
    usual = (np.full((SIDE // 5, SIDE // 5), value, "float32") for value in (0.3, 0.15, 0.2, 0.15))
    normal = Normal(*usual)
    monkeypatch.setattr(day_map, "normal_of", lambda month: normal)
    return given


def outline(place):
    rows, columns = place
    left, right = BOUNDS[0] + columns.start * 500, BOUNDS[0] + columns.stop * 500
    top, bottom = BOUNDS[3] - rows.start * 500, BOUNDS[3] - rows.stop * 500
    return {"type": "Polygon", "coordinates": [[(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]]}


def look(path, place):
    with rasterio.open(path) as file:
        return view(file, datetime(2026, 7, 15, 6, 41, tzinfo=UTC), *day_map.inside(file, outline(place)))


def test_a_day_with_a_bloom_and_a_plume(service, tmp_path):
    read = check_day(DAY, tmp_path / "map.tif")
    assert service.asked == [("colour", DAY), ("heat", DAY)]
    assert read.units_spent == 8.5 and read.captured_at == datetime(2026, 7, 15, 6, 41, tzinfo=UTC)
    found = read.found
    assert (found.result, found.detector) == ("possible_slicks", "colour-map-2")
    assert found.checkable_share > 0.9 and set(found.left_out) == {"clouds", "shore", "no_normal"}
    assert found.left_out["shore"] == 0.05 and found.left_out["no_normal"] == 0
    assert found.checkable_share + sum(found.left_out.values()) == pytest.approx(1, abs=0.002)
    plume, bloom = found.patches            # the larger one first
    assert (plume.likely_type, bloom.likely_type) == ("muddy_water", "algae")
    assert (plume.type_confidence, bloom.type_confidence) == ("medium", "medium")
    assert bloom.type_reasons == ["Chlorophyll here is 16 times higher than normal for July (32 mg/m3).", "The water is 26 °C."]
    assert bloom.area_km2 == pytest.approx(100, rel=0.1) and bloom.length_km == pytest.approx(14, abs=1)
    assert (bloom.contrast_db, bloom.wind_ms) == (None, None)
    x, y = transform_geom("EPSG:4326", CRS, {"type": "Point", "coordinates": (bloom.centre_lon, bloom.centre_lat)})["coordinates"]
    assert (x, y) == pytest.approx((BOUNDS[0] + 110 * 500, BOUNDS[3] - 70 * 500), abs=600)
    assert bloom.score == 100               # 16 times normal
    assert bloom.outline["type"] == "MultiPolygon" and 49 < bloom.outline["coordinates"][0][0][0][0] < 52


def test_the_picture_is_large_and_shows_the_bloom(service, tmp_path):
    bloom = check_day(DAY, tmp_path / "map.tif").found.patches[1]
    with rasterio.MemoryFile(bloom.picture) as memory, memory.open(driver="PNG") as file:
        picture = file.read().astype(int)
    height, width = picture.shape[1:]
    assert 500 <= height <= 700 and width == 2 * height + 6
    middle, quiet = picture[:, height // 2, height // 2], picture[:, height * 3 // 4, height // 4]
    assert middle.sum() > quiet.sum() + 150        # algae are bright, a quiet sea is dark
    assert tuple(picture[:, 10, height // 2]) == (60, 60, 60)       # north of the map


def test_what_was_not_seen_is_grey_in_the_picture(service, tmp_path):
    chlorophyll = service.colour.chlorophyll.copy()
    chlorophyll[:20, :20] = np.nan
    service.colour = replace(service.colour, chlorophyll=chlorophyll)
    bloom = check_day(DAY, tmp_path / "map.tif").found.patches[1]
    with rasterio.MemoryFile(bloom.picture) as memory, memory.open(driver="PNG") as file:
        picture = file.read()
    # The picture begins 30 pixels of the map north of it, and 10 pixels inside of its west side. Each is 3 points.
    assert tuple(picture[:, 40 * 3, 5 * 3]) == (60, 60, 60) and tuple(picture[:, 60 * 3, 5 * 3]) != (60, 60, 60)


def test_the_stored_map_answers_for_a_place(service, tmp_path):
    check_day(DAY, tmp_path / "map.tif")
    bloom = look(tmp_path / "map.tif", BLOOM)
    assert bloom.seen_share == 1 and bloom.shares["algae"] > 0.8 and bloom.shares["muddy_water"] == 0
    assert bloom.chlorophyll == pytest.approx(31.6, rel=0.02) and bloom.chlorophyll_times == pytest.approx(15.8, rel=0.02)
    assert bloom.mud == pytest.approx(1.6, rel=0.02) and bloom.mud_times == pytest.approx(1, rel=0.02)
    assert bloom.water_temp_c == pytest.approx(26, abs=0.1)
    quiet = look(tmp_path / "map.tif", (slice(20, 30), slice(20, 30)))
    assert quiet.shares == {"algae": 0, "muddy_water": 0} and quiet.chlorophyll_times == pytest.approx(1, rel=0.02)
    # A place smaller than a pixel, and one outside of the map.
    assert look(tmp_path / "map.tif", (slice(70.2, 70.4), slice(110.2, 110.4))).shares["algae"] == 1
    outside = look(tmp_path / "map.tif", (slice(-60, -40), slice(20, 30)))
    assert (outside.seen_share, outside.chlorophyll, outside.water_temp_c) == (0, None, None)


def test_clouds_everywhere_make_the_day_not_reliable(service, tmp_path):
    nothing = np.full((SIDE, SIDE), np.nan, "float32")
    service.colour = measured(chlorophyll=nothing, mud=nothing)
    read = check_day(DAY, tmp_path / "map.tif")
    assert (read.found.result, read.found.checkable_share, read.found.patches) == ("not_reliable", 0, [])
    assert service.asked == [("colour", DAY)] and read.units_spent == 7.5       # no heat for clouds
    assert look(tmp_path / "map.tif", BLOOM).seen_share == 0


def test_a_quiet_day_has_no_finds(service, tmp_path):
    service.colour = measured(chlorophyll=np.full((SIDE, SIDE), 0.3, "float32"), mud=np.full((SIDE, SIDE), 0.2, "float32"))
    assert check_day(DAY, tmp_path / "map.tif").found.result == "nothing_found"


def test_sea_without_a_normal_value_is_not_called_cloudy(service, tmp_path, monkeypatch):
    """In December and January nobody knows what is normal in almost half of the sea."""
    known = day_map.normal_of(7)
    half = known.mud.copy()
    half[:, :20] = np.nan
    monkeypatch.setattr(day_map, "normal_of", lambda month: replace(known, mud=half))
    left_out = check_day(DAY, tmp_path / "map.tif").found.left_out
    assert left_out["no_normal"] == pytest.approx(0.475, abs=0.001) and left_out["clouds"] < 0.03


def test_a_day_without_a_pass_is_an_error_to_try_again(service, tmp_path):
    service.colour = measured(captured_at=None)
    with pytest.raises(MapError, match="no map of 2026-07-15 yet") as raised:
        check_day(DAY, tmp_path / "map.tif")
    assert raised.value.units_spent == 7.5


@pytest.mark.parametrize("problem", [MapError("The map cannot be read", 1.0), ServiceError("Copernicus is away", 1.0)])
def test_the_map_works_without_the_temperature(service, tmp_path, problem):
    service.heat = problem
    read = check_day(DAY, tmp_path / "map.tif")
    assert len(read.found.patches) == 2 and read.units_spent == 8.5
    assert look(tmp_path / "map.tif", BLOOM).water_temp_c is None
