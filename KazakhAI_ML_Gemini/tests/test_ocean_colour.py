"""Daily maps from the Copernicus service, with an answer that we made ourselves."""

import io
import json
import tarfile
from datetime import date, datetime, timezone

import numpy as np
import pytest
from rasterio.io import MemoryFile

from src.area.area import sea_mask
from src.images import ocean_colour, radar
from src.images.ocean_colour import MapError, fetch_colour, fetch_heat, map_bounds

DAY = date(2026, 7, 13)


class Service:
    """Stands in for Copernicus: gives a token, then the answer."""

    def __init__(self, layers=None, told=None, raw=None):
        self.layers, self.told, self.raw, self.asked = layers, told, raw, None

    def post(self, url, data=None, json=None, **options):  # noqa: A002
        if url == radar.TOKEN_URL:
            return Answer(body={"access_token": "t", "expires_in": 600})
        self.asked = json
        return Answer(content=self.raw or self._tar(), headers={"x-processingunits-spent": "7.5"})

    def _tar(self):
        size = self.asked["output"]
        pixels = np.zeros((len(self.layers), size["height"], size["width"]), np.uint16)
        for layer, values in zip(pixels, self.layers):
            layer[:10] = values
        with MemoryFile() as memory:
            with memory.open(driver="GTiff", count=len(pixels), height=size["height"], width=size["width"], dtype="uint16") as file:
                file.write(pixels)
            tiff = memory.read()
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w") as tar:
            for name, content in (("default.tif", tiff), ("userdata.json", json.dumps(self.told).encode())):
                info = tarfile.TarInfo(name)
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
        return packed.getvalue()


class Answer:
    def __init__(self, status=200, body=None, content=b"", headers=None):
        self.status_code, self._body, self.content, self.headers = status, body, content, headers or {}

    def json(self):
        return self._body


@pytest.fixture(autouse=True)
def login(monkeypatch):
    monkeypatch.setenv("CDSE_CLIENT_ID", "me")
    monkeypatch.setenv("CDSE_CLIENT_SECRET", "secret")


def test_the_map_covers_all_watched_sea():
    left, bottom, right, top = map_bounds()
    whole = sea_mask((left - 40_000, bottom - 40_000, right + 40_000, top + 40_000))
    assert whole.sum() == sea_mask((left, bottom, right, top)).sum() > 0
    assert all(side % 1 == 0 for side in (left, bottom)) and (right - left) % 5000 == (top - bottom) % 5000 == 0


@pytest.mark.filterwarnings("ignore::rasterio.errors.NotGeoreferencedWarning")
def test_a_colour_map_has_values_light_and_the_time_of_the_pass():
    # As the script at Copernicus writes them: 10 mg/m3, 1 g/m3, and four reflectances.
    service = Service([25000, 20000, 6000, 6500, 5500, 5050],
                      {"times": ["2026-07-13T07:41:10Z", "2026-07-13T07:01:22Z"]})
    found = fetch_colour(DAY, session=service)
    assert found.chlorophyll[0, 0] == pytest.approx(1) and found.mud[0, 0] == pytest.approx(0)
    assert found.light[:, 0, 0] == pytest.approx([0.02, 0.03, 0.01, 0.001], abs=1e-5)
    assert np.isnan(found.chlorophyll[10:]).all() and np.isnan(found.light[:, 10:]).all()
    assert found.captured_at == datetime(2026, 7, 13, 7, 1, 22, tzinfo=timezone.utc) and found.units_spent == 7.5
    left, bottom, right, top = map_bounds()
    assert found.chlorophyll.shape == ((top - bottom) / 500, (right - left) / 500) and found.bounds == map_bounds()
    asked = service.asked["input"]["data"][0]
    assert asked["type"] == "sentinel-3-olci-l2"
    assert asked["dataFilter"]["timeRange"] == {"from": "2026-07-13T00:00:00Z", "to": "2026-07-13T23:59:59Z"}


@pytest.mark.filterwarnings("ignore::rasterio.errors.NotGeoreferencedWarning")
@pytest.mark.parametrize("told", [None, {}, {"times": []}])
def test_a_day_without_a_pass_has_no_time(told):
    found = fetch_colour(DAY, session=Service([0] * 6, told))
    assert found.captured_at is None and np.isnan(found.mud).all()


@pytest.mark.filterwarnings("ignore::rasterio.errors.NotGeoreferencedWarning")
def test_the_heat_map_is_in_degrees():
    service = Service([29800, 29700], {})
    warmth, units = fetch_heat(DAY, session=service)
    # 298 K and 297 K at the satellite. The air dimmed them by about 2.5 degrees.
    assert warmth[0, 0] == pytest.approx(298 + 1 + 1.5 - 273.15, abs=0.01) and np.isnan(warmth[10:]).all()
    left, bottom, right, top = map_bounds()
    assert warmth.shape == ((top - bottom) / 1000, (right - left) / 1000) and units == 7.5
    assert service.asked["input"]["data"][0]["dataFilter"]["orbitDirection"] == "DESCENDING"    # by day


@pytest.mark.filterwarnings("ignore::rasterio.errors.NotGeoreferencedWarning")
@pytest.mark.parametrize("raw, layers", [(b"no tar", None), (None, [1, 2])])
def test_an_answer_that_is_not_a_map_is_refused(raw, layers):
    with pytest.raises(MapError):
        fetch_colour(DAY, session=Service(layers, {}, raw))


def test_the_grids_fit_into_each_other():
    assert ocean_colour.BOX_M % ocean_colour.STEP_M == ocean_colour.BOX_M % ocean_colour.HEAT_STEP_M == 0
    assert ocean_colour.BOX_M % ocean_colour.NORMAL_STEP_M == 0
