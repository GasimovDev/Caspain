import numpy as np
import pytest
import rasterio
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

import fetch_radar
from fetch_radar import read_image, shrink


def test_shrinking_averages_the_power_and_not_the_decibels():
    db = np.full((8, 8), -20.0)
    db[:4, :2] = -10.0
    assert shrink(db).shape == (2, 2)
    assert shrink(db)[0, 0] == pytest.approx(10 * np.log10((0.1 + 0.01) / 2), abs=0.02)
    assert shrink(db)[1, 1] == pytest.approx(-20, abs=0.02)


def test_a_block_that_is_mostly_empty_stays_empty():
    db = np.full((8, 8), -20.0)
    db[:3, :4] = np.nan
    db[4:5, 4:8] = -np.inf
    small = shrink(db)
    assert np.isnan(small[0, 0])
    assert small[1, 1] == pytest.approx(-20, abs=0.02)


def test_an_image_keeps_its_place():
    with MemoryFile() as memory:
        with memory.open(driver="GTiff", width=16, height=16, count=2, dtype="float32", crs="EPSG:4326",
                         transform=from_origin(50, 42, 1e-4, 1e-4)) as image:
            image.write(np.full((2, 16, 16), -15, "float32"))
        data, place, crs = read_image(memory.read())
    assert data.shape == (2, 4, 4) and crs == "EPSG:4326"
    assert place.tolist() == pytest.approx([1e-4, 0, 50, 0, -1e-4, 42])


def test_parts_arrive_in_order(monkeypatch):
    whole = bytes(range(256)) * 10
    monkeypatch.setattr(fetch_radar, "PART", 100)
    monkeypatch.setattr(fetch_radar, "ask", lambda url, first, last: (whole[first:last + 1], len(whole)))
    assert b"".join(fetch_radar.parts("", len(whole))) == whole
