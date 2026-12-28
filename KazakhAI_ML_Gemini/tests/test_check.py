"""One stored image is opened, looked through and turned into an answer."""
from datetime import datetime, timezone

import numpy as np
import pytest
import rasterio
from affine import Affine
from rasterio.warp import transform

import src.detection.check as check_module
from src.detection.check import CheckError, check_image
from src.detection.conditions import Conditions, WeatherNotReady
from src.images import files

# Open sea on the grid of the images, 60 km west of Aktau.
LEFT, TOP, KM = 440_000, 4_790_000, 25
CAPTURED = datetime(2025, 8, 16, 2, 43, 53, tzinfo=timezone.utc)

class Stored:
    """An image in the file store, and the weather that the test chooses for it."""
    def __init__(self, folder):
        self.folder, self.wind, self.ice, self.asked = folder, 6.0, 0.0, []
        self.db = np.full((40 * KM, 40 * KM), -18.0)

    def save(self, resolution=40, bands=2):
        grain = 10 * np.log10(np.random.default_rng(1).gamma(14, 1 / 14, self.db.shape))
        level = np.round((self.db + grain + 60) * 500).astype(np.uint16)
        path = self.folder / "image.tif"
        with rasterio.open(path, "w", driver="GTiff", width=level.shape[1], height=level.shape[0], count=bands,
                           dtype="uint16", crs="EPSG:32639", nodata=0,
                           transform=Affine(resolution, 0, LEFT, 0, -resolution, TOP)) as out:
            for band in range(1, bands + 1):
                out.write(level if band == 1 else np.zeros_like(level), band)
        saved = files.save(path, "radar/2025/08/image.tif")
        return {"image_id": "A", "captured_at": CAPTURED, "file_key": saved.key, "file_sha256": saved.sha256}

    def conditions(self, when):
        self.asked.append(when)
        squares = np.ones((40, 40), np.float32)
        return Conditions(wind_ms=squares * self.wind, ice_share=squares * self.ice,
                          transform=Affine(0.25, 0, 46, 0, -0.25, 48), source="a weather model")

@pytest.fixture
def stored(tmp_path, monkeypatch):
    monkeypatch.delenv("BUCKET", raising=False)
    monkeypatch.setenv("IMAGE_DIR", str(tmp_path / "images"))
    stored = Stored(tmp_path)
    monkeypatch.setattr(check_module, "conditions_at", stored.conditions)
    return stored

def test_dark_line_is_a_possible_slick(stored):
    stored.db[10 * KM:30 * KM, 20 * KM:21 * KM] -= 5
    found = check_image(stored.save())
    assert found.result == "possible_slicks" and len(found.patches) == 1
    assert found.checkable_share > 0.99 and set(found.left_out) == {"shore", "ice", "wind", "calm_water"}
    assert (found.wind_low_ms, found.wind_high_ms, found.weather_source) == (6, 6, "a weather model")
    assert found.detector == "dark-patch-1" and stored.asked == [CAPTURED]
    patch = found.patches[0]
    (lon,), (lat,) = transform("EPSG:32639", "EPSG:4326", [LEFT + 20_500], [TOP - 20_000])
    assert patch.centre_lon == pytest.approx(lon, abs=0.002) and patch.centre_lat == pytest.approx(lat, abs=0.002)
    assert patch.area_km2 == pytest.approx(20, rel=0.2) and 0 <= patch.score <= 100
    assert patch.outline["type"] == "MultiPolygon"
    points = np.array([point for polygon in patch.outline["coordinates"] for point in polygon[0]])
    assert abs(points - [lon, lat]).max() < 0.15          # degrees, longitude first

def test_quiet_sea_is_nothing_found(stored):
    found = check_image(stored.save())
    assert (found.result, found.patches) == ("nothing_found", [])

@pytest.mark.parametrize("wind,ice,reason", [(1.0, 0, "wind"), (14.0, 0, "wind"), (6.0, 0.9, "ice")])
def test_sea_that_nobody_can_judge_is_not_reliable(stored, wind, ice, reason):
    stored.wind, stored.ice = wind, ice
    stored.db[10 * KM:30 * KM, 20 * KM:21 * KM] -= 5
    found = check_image(stored.save())
    assert (found.result, found.patches, found.checkable_share) == ("not_reliable", [], 0)
    assert found.left_out[reason] == 1

@pytest.mark.parametrize("share,result", [(0.49, "not_reliable"), (0.5, "nothing_found")])
def test_half_of_the_sea_must_be_checkable(stored, monkeypatch, share, result):
    from src.detection.detector import Detection
    monkeypatch.setattr(check_module, "find_patches", lambda *_: Detection([], share, {"ice": 1 - share}, 3, 4))
    assert check_image(stored.save()).result == result

def test_everything_in_a_result_fits_in_the_database(stored, db):
    from tests_support import store_image
    stored.db[10 * KM:30 * KM, 20 * KM:21 * KM] -= 5
    store_image(db, "A", CAPTURED)
    now = datetime(2026, 12, 28, tzinfo=timezone.utc)
    image = {**db.claim_check(now), **stored.save()}
    db.check_done(image, check_image(image), now)
    assert db.count_checks() == {"done": 1} and len(db.patches_of("A")) == 1

def test_changed_file_is_not_used(stored):
    image = {**stored.save(), "file_sha256": "0" * 64}
    with pytest.raises(CheckError, match="^The stored file has changed since it was downloaded.$"):
        check_image(image)

def test_missing_file(stored):
    with pytest.raises(files.FileError, match="There is no stored file gone.tif"):
        check_image({**stored.save(), "file_key": "gone.tif"})

def test_file_that_is_no_image(stored):
    (stored.folder / "x").write_bytes(b"not an image")
    saved = files.save(stored.folder / "x", "x.tif")
    with pytest.raises(CheckError, match="^The stored file cannot be read as a radar image.$"):
        check_image({**stored.save(), "file_key": "x.tif", "file_sha256": saved.sha256})

def test_image_on_another_grid_is_refused(stored):
    with pytest.raises(CheckError, match="grid"):
        check_image(stored.save(resolution=10))

def test_missing_weather_is_told_before_the_file_is_fetched(stored, monkeypatch):
    def away(when):
        raise WeatherNotReady("No weather yet")
    monkeypatch.setattr(check_module, "conditions_at", away)
    with pytest.raises(WeatherNotReady):
        check_image({**stored.save(), "file_key": "gone.tif"})
