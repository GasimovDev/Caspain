"""One stored image is opened, looked through and turned into an answer."""
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest
import rasterio
from affine import Affine
from rasterio.warp import transform

import src.detection.check as check_module
from src.detection.check import CheckError, check_image
from src.detection.conditions import Conditions, WeatherNotReady
from src.detection.kind import NETWORK_AGREES, NETWORK_DOUBTS
from src.detection.network import Network
from src.images import files

HERE = Path(__file__).parent
# Open sea on the grid of the images, 60 km west of Aktau.
LEFT, TOP, KM = 440_000, 4_790_000, 25
CAPTURED = datetime(2025, 8, 16, 2, 43, 53, tzinfo=timezone.utc)

class Stored:
    """An image in the file store, and the weather that the test chooses for it."""
    def __init__(self, folder):
        self.folder, self.wind, self.ice, self.asked = folder, 6.0, 0.0, []
        self.db = np.full((40 * KM, 40 * KM), -18.0)

    def save(self, resolution=40, bands=2, valid_share=1.0, vh_db=None):
        grain = 10 * np.log10(np.random.default_rng(1).gamma(14, 1 / 14, self.db.shape))
        level = np.round((self.db + grain + 60) * 500).astype(np.uint16)
        path = self.folder / "image.tif"
        with rasterio.open(path, "w", driver="GTiff", width=level.shape[1], height=level.shape[0], count=bands,
                           dtype="uint16", crs="EPSG:32639", nodata=0,
                           transform=Affine(resolution, 0, LEFT, 0, -resolution, TOP)) as out:
            for band in range(1, bands + 1):
                out.write(level if band == 1 else np.zeros_like(level) if vh_db is None else
                          np.full_like(level, round((vh_db + 60) * 500)), band)
        saved = files.save(path, "radar/2025/08/image.tif")
        return {"image_id": "A", "platform": "sentinel-1a", "noise_db": None, "captured_at": CAPTURED, "file_key": saved.key, "file_sha256": saved.sha256,
                "valid_share": valid_share}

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
    assert found.checkable_share > 0.99 and set(found.left_out) == {"shore", "ice", "wind", "calm_water", "no_data"}
    assert (found.wind_low_ms, found.wind_high_ms, found.weather_source) == (6, 6, "a weather model")
    assert found.detector == "dark-patch-3" and stored.asked == [CAPTURED]
    patch = found.patches[0]
    (lon,), (lat,) = transform("EPSG:32639", "EPSG:4326", [LEFT + 20_500], [TOP - 20_000])
    assert patch.centre_lon == pytest.approx(lon, abs=0.002) and patch.centre_lat == pytest.approx(lat, abs=0.002)
    assert patch.area_km2 == pytest.approx(20, rel=0.2) and 0 <= patch.score <= 100
    assert patch.outline["type"] == "MultiPolygon"
    points = np.array([point for polygon in patch.outline["coordinates"] for point in polygon[0]])
    assert abs(points - [lon, lat]).max() < 0.15          # degrees, longitude first

def test_every_find_has_its_picture(stored):
    from rasterio.io import MemoryFile
    stored.db[10 * KM:30 * KM, 10 * KM:11 * KM] -= 5
    stored.db[10 * KM:20 * KM, 20 * KM:21 * KM] -= 5
    found = check_image(stored.save())
    assert len(found.patches) == 2 and found.patches[0].picture != found.patches[1].picture
    for patch in found.patches:
        with MemoryFile(patch.picture) as memory, memory.open() as image:
            colours = image.read()
        assert colours.shape == (3, 500, 1006)
        for colour in ((255, 40, 40), (80, 160, 255)):    # itself in red and the other one in blue
            assert np.all(colours == np.array(colour)[:, None, None], axis=0)[:, 506:].any()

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

@pytest.mark.parametrize("platform,noise_db,left_out", [
    ("sentinel-1a", None, 1), ("sentinel-1z", None, 1), ("kazsar-1", None, 0), ("kazsar-1", -28.0, 1), ("kazsar-1", -34.0, 0)])
def test_the_limit_of_dark_sea_belongs_to_the_satellite(stored, platform, noise_db, left_out):
    """-26 dB was measured on Sentinel-1. Another radar can see waves in darker sea, or only its noise in brighter one."""
    stored.db -= 12          # -30 dB
    found = check_image({**stored.save(), "platform": platform, "noise_db": noise_db})
    assert found.left_out["calm_water"] == left_out
    assert found.result == ("not_reliable" if left_out else "nothing_found")

def test_missing_data_counts_as_sea_that_nobody_can_judge(stored):
    found = check_image(stored.save(valid_share=0.04))
    assert (found.result, found.checkable_share, found.left_out["no_data"]) == ("not_reliable", 0.04, 0.96)
    stored.ice = 0.9
    found = check_image(stored.save(valid_share=0.7))
    assert (found.checkable_share, found.left_out["ice"], found.left_out["no_data"]) == (0, 0.7, 0.3)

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

# Three forecasts, each with the wind of a week for the whole world, as NOAA sends it.
FORECASTS = """
import re
from datetime import datetime, timedelta, timezone
from src.detection import conditions
from src.forecasting.wind import wind_for
from test_conditions import FIELDS, Answer, message
sizes = dict(UGRD=5, VGRD=5, LAND=0, ICEC=0)
parts = [message(np.random.default_rng(1).normal(0, sizes[name[:4]], (721, 1440)), west=-180, north=90) for name in FIELDS]
starts = np.cumsum([0, *map(len, parts)])
index = "".join(f"{n}:{start}:d=x:{name}:x:\\n" for n, (start, name) in enumerate(zip(starts, FIELDS), 1)).encode()
content = b"".join(parts)
def get(url, headers=None, **options):
    if url.endswith(".idx"):
        return Answer(200, index)
    first, last = headers["Range"].removeprefix("bytes=").split("-")
    return Answer(206, content[int(first):int(last) + 1 if last else None])
conditions.requests.get = get
for week in range(3):
    start = datetime(2026, 12, 1, 2, 43, tzinfo=timezone.utc) + timedelta(days=8 * week)
    wind_for(start, 168, start + timedelta(hours=9))
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads the memory use from /proc")
@pytest.mark.parametrize("before", ["", FORECASTS], ids=["alone", "after forecasts"])
def test_largest_image_fits_in_the_server(stored, before):
    """The worker on Railway has 1 GB of memory for everything. The largest box around 33 seconds
    of the watched sea has 47 million points, and a net of dark lines makes one very large patch."""
    tile = np.random.default_rng(1).normal(-18, 1.2, (550, 550))
    quiet = tile.copy()
    tile[::25], tile[:, ::25] = -24, -24
    tile, quiet = (np.round((part + 60) * 500).astype(np.uint16) for part in (tile, quiet))
    path = stored.folder / "large.tif"
    with rasterio.open(path, "w", driver="GTiff", width=6050, height=7700, count=1, dtype="uint16", crs="EPSG:32639",
                       nodata=0, transform=Affine(40, 0, LEFT - 100_000, 0, -40, TOP + 200_000)) as out:
        for top in range(0, 7700, 550):
            row = np.tile(quiet if top < 1100 else tile, (1, 11))
            if top == 550:           # 100 km long, for a picture of the largest size
                row[-20:, 1500:4000] -= 3000
            out.write(row, 1, window=((top, top + 550), (0, 6050)))
    saved = files.save(path, "large.tif")
    script = """
import time
import numpy as np
from affine import Affine
import src.worker
import src.detection.check as check
from src.detection.conditions import Conditions
""" + before + f"""
squares = np.ones((40, 40), np.float32)
check.conditions_at = lambda when: Conditions(squares * 6, squares * 0, Affine(0.25, 0, 46, 0, -0.25, 48), "test")
began = time.monotonic()
found = check.check_image(dict(image_id="A", platform="sentinel-1a", captured_at=None, file_key="large.tif", file_sha256="{saved.sha256}", valid_share=1))
seconds = round(time.monotonic() - began)
status = dict(line.split(":", 1) for line in open("/proc/self/status"))
print(int(status["VmHWM"].split()[0]) // 1024, seconds, max(patch.length_km for patch in found.patches))
"""
    settings = {**os.environ, **server_settings(), "PYTHONPATH": os.pathsep.join([str(HERE.parent), str(HERE)])}
    done = subprocess.run([sys.executable, "-c", script], env=settings, capture_output=True, text=True, timeout=100)
    assert done.returncode == 0, done.stderr
    megabytes, seconds, longest = map(float, done.stdout.split())
    assert megabytes < 700 and seconds < 60 and longest > 92, done.stdout


def server_settings():
    """The settings that the Dockerfile gives to the worker."""
    lines = (HERE.parents[1] / "Dockerfile").read_text().replace("\\\n", " ").splitlines()
    return dict(pair.split("=", 1) for line in lines if line.startswith("ENV ") for pair in line.split()[1:])


class Opinion:
    """Stands in for the network: it takes the upper half of the image for oil."""
    def __init__(self, monkeypatch, sure=0.8):
        self.images, self.asked, self.sure = [], [], sure
        network = Network("radar-net-9", ("oil",), {"oil_from": "0.6"}, None)
        monkeypatch.setattr(check_module, "load", {"radar": network}.get)
        monkeypatch.setattr(check_module, "run", self.run)
    def run(self, network, image, seen):
        self.images.append(image)
        self.asked.append(seen)
        chance = np.where(seen, 0.1, np.nan).astype(np.float32)
        chance[:250][seen[:250]] = self.sure
        return chance[None]

def two_lines(stored):
    stored.db[5 * KM:15 * KM, 10 * KM:11 * KM] -= 5
    stored.db[25 * KM:35 * KM, 28 * KM:29 * KM] -= 5

def test_the_network_gives_a_second_opinion_on_each_find(stored, monkeypatch):
    opinion = Opinion(monkeypatch)
    two_lines(stored)
    found = check_image(stored.save(vh_db=-27))
    assert found.detector == "dark-patch-3 with radar-net-9"
    north, south = sorted(found.patches, key=lambda patch: -patch.centre_lat)
    assert (north.network_agrees, north.likely_type, north.type_confidence) == (True, "oil", "low")
    assert (south.network_agrees, south.likely_type, south.type_confidence) == (False, "oil", "low")
    assert north.type_reasons[-1] == NETWORK_AGREES and south.type_reasons[-1] == NETWORK_DOUBTS
    (image,), (seen,) = opinion.images, opinion.asked
    assert image.shape == (2, 500, 500) and image.dtype == np.float32
    assert image[0, 5, 5] == pytest.approx(-18, abs=2) and image[1, 5, 5] == pytest.approx(-27, abs=0.1)
    assert 0 < seen.mean() < 0.02                  # it only looks at the finds

def test_a_find_that_the_network_marks_in_a_few_points_only_is_not_confirmed(stored, monkeypatch):
    Opinion(monkeypatch)
    stored.db[18 * KM:38 * KM, 10 * KM:11 * KM] -= 5        # a tenth of it is in the upper half
    (slick,) = check_image(stored.save(vh_db=-27)).patches
    assert slick.network_agrees is False

def test_without_a_find_the_network_is_not_asked(stored, monkeypatch):
    opinion = Opinion(monkeypatch)
    found = check_image(stored.save(vh_db=-27))
    assert found.patches == [] and not opinion.images

@pytest.mark.parametrize("change, options", [({"platform": "iceye"}, {"vh_db": -27}), ({}, {}), ({}, {"bands": 1})])
def test_on_other_images_the_network_has_no_opinion(stored, monkeypatch, change, options):
    """The network has only learned from images of Sentinel-1 with both bands."""
    opinion = Opinion(monkeypatch)
    two_lines(stored)
    found = check_image({**stored.save(**options), **change})
    assert found.detector == "dark-patch-3" and not opinion.images
    assert [(slick.network_agrees, slick.type_confidence) for slick in found.patches] == [(None, "low")] * 2

def test_a_network_that_fails_has_no_opinion(stored, monkeypatch):
    Opinion(monkeypatch)
    def broken(*given):
        raise RuntimeError("out of memory")
    monkeypatch.setattr(check_module, "run", broken)
    two_lines(stored)
    found = check_image(stored.save(vh_db=-27))
    assert found.detector == "dark-patch-3" and [slick.network_agrees for slick in found.patches] == [None, None]

def test_without_a_usable_network_the_rules_look_alone(stored, monkeypatch):
    monkeypatch.setattr(check_module, "load", {}.get)
    two_lines(stored)
    assert check_image(stored.save(vh_db=-27)).detector == "dark-patch-3"
