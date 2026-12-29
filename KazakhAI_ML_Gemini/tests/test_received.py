"""An image that another satellite's owner sends is put on our grid, or refused with a reason."""
import subprocess
import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest
import rasterio
from affine import Affine
from rasterio.control import GroundControlPoint
from rasterio.enums import ColorInterp
from rasterio.warp import transform
from rasterio.windows import Window

from src.area.area import CRS, sea_part
from src.images.received import ReceivedError, place_on_grid

# Open sea west of Aktau, 25 km by 25 km, with a dark line of 20 km by 1 km from north to south.
LEFT, TOP, SIDE = 440_000, 4_790_000, 25_000
LINE = (450_000, 4_767_000, 451_000, 4_787_000)
SEA_DB, LINE_DB = -18.0, -26.0
MIDDLE = (LEFT + SIDE / 2, TOP - SIDE / 2)

def sea_db(x, y):
    left, bottom, right, top = LINE
    return np.where((x >= left) & (x < right) & (y >= bottom) & (y < top), LINE_DB, SEA_DB)

def as_stored(db, values, factor):
    if values == "db":
        return db.astype(np.float32)
    power = 10 ** (db / 10) / factor
    return (power if values == "power" else np.sqrt(power)).astype(np.float32)

def send(path, place=Affine(40, 0, LEFT, 0, -40, TOP), size=(SIDE // 40, SIDE // 40), crs=CRS, values="db",
         factor=1.0, points=False, nodata=None, change=None, dtype=None, **options):
    """Writes an image of the sea as its owner may store it, and returns what place_on_grid is told about it."""
    width, height = size
    columns, rows = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    x, y = place @ (columns, rows)
    if crs != CRS:
        x, y = (np.array(part).reshape(columns.shape) for part in transform(crs, CRS, x.ravel(), y.ravel()))
    pixels = as_stored(sea_db(x, y), values, factor)
    if change:
        pixels = change(pixels)
    where = dict(crs=crs, transform=place)
    if points:
        corners = [(row, column) for row in np.linspace(0, height, 5) for column in np.linspace(0, width, 5)]
        where = dict(crs=crs, gcps=[GroundControlPoint(row, column, *(place @ (column, row))) for row, column in corners])
    with rasterio.open(path, "w", driver="GTiff", width=width, height=height, count=1, dtype=dtype or pixels.dtype,
                       nodata=nodata, **where, **options) as file:
        file.write(pixels.astype(dtype) if dtype else pixels, 1)
    return dict(values=values, factor=factor)

def placed(tmp_path, told, **more):
    target = tmp_path / "grid.tif"
    result = place_on_grid(tmp_path / "sent.tif", target, **{"image_id": "A", "polarisation": "VV", **told, **more})
    with rasterio.open(target) as file:
        return result, file.read(1), file.profile, file

def line_in(level, place):
    """The area in km2 and the middle of everything that is darker than halfway between sea and line."""
    rows, columns = np.nonzero((level > 0) & (level / 500 - 60 < (SEA_DB + LINE_DB) / 2))
    x, y = place @ (columns + 0.5, rows + 0.5)
    return len(rows) * 0.0016, x.mean(), y.mean()

def refusal(tmp_path, told, **more):
    with pytest.raises(ReceivedError) as refused:
        placed(tmp_path, told, **more)
    assert not (tmp_path / "grid.tif").exists()
    return str(refused.value)

# ------------------------------------------------------------------ what comes in
@pytest.mark.parametrize("values,factor", [("db", 1.0), ("power", 1.0), ("power", 0.002), ("amplitude", 1.23e-6)])
def test_every_unit_gives_the_same_brightness(tmp_path, values, factor):
    result, level, profile, _ = placed(tmp_path, send(tmp_path / "sent.tif", values=values, factor=factor))
    db = level[level > 0] / 500 - 60
    assert np.percentile(db, 50) == pytest.approx(SEA_DB, abs=0.1) and db.min() == pytest.approx(LINE_DB, abs=0.1)
    assert (profile["dtype"], profile["count"], profile["nodata"], profile["crs"]) == ("uint16", 1, 0, CRS)
    assert result.valid_share > 0.98 and result.sea_area_km2 == pytest.approx(625, rel=0.02)

def test_whole_numbers_as_most_companies_send_them(tmp_path):
    told = send(tmp_path / "sent.tif", values="amplitude", factor=1.23e-6, dtype="uint16")
    _, level, _, _ = placed(tmp_path, told)
    assert np.percentile(level[level > 0] / 500 - 60, 50) == pytest.approx(SEA_DB, abs=0.1)

def degrees():
    (west, east), (south, north) = transform(CRS, "EPSG:4326", [LEFT, LEFT + SIDE], [TOP - SIDE, TOP])
    return Affine(0.0004, 0, west, 0, -0.0004, north), (int((east - west) / 0.0004), int((north - south) / 0.0004)), "EPSG:4326"

def next_zone():
    (x,), (y,) = transform(CRS, "EPSG:32640", [LEFT], [TOP])
    return Affine(20, 0, x + 500, 0, -20, y - 500), (1250, 1250), "EPSG:32640"

@pytest.mark.parametrize("place,size,crs,points", [
    (*degrees(), False), (*next_zone(), False), (Affine(75, 0, LEFT, 0, -75, TOP), (333, 333), CRS, False),
    (Affine(6, 0, LEFT, 0, -6, TOP), (4166, 4166), CRS, False), (*degrees(), True)],
    ids=["degrees", "next zone, 20 m", "75 m", "6 m", "control points only"])
def test_every_map_puts_the_line_at_its_place(tmp_path, place, size, crs, points):
    told = send(tmp_path / "sent.tif", place, size, crs, values="amplitude", factor=1e-6, points=points)
    result, level, profile, _ = placed(tmp_path, told)
    area, x, y = line_in(level, profile["transform"])
    assert area == pytest.approx(20, rel=0.05)
    assert abs(x - 450_500) < 80 and abs(y - 4_777_000) < 80
    assert profile["transform"].a == 40 and profile["transform"].c % 40 == 0 and profile["transform"].f % 40 == 0
    assert result.valid_share > 0.98

def test_empty_corners_of_a_turned_image_are_not_missing_sea(tmp_path):
    turned = Affine.translation(*MIDDLE) @ Affine.rotation(20) @ Affine.scale(40, -40) @ Affine.translation(-300, -300)
    result, level, _, _ = placed(tmp_path, send(tmp_path / "sent.tif", turned, (600, 600)))
    assert result.valid_share > 0.98 and result.sea_area_km2 == pytest.approx(576, rel=0.03)
    # The same image as its owner may have turned it already: north is up and the corners hold no data.
    def corners(pixels):
        row, column = np.indices(pixels.shape) - 312
        across, down = column * np.cos(0.35) + row * np.sin(0.35), row * np.cos(0.35) - column * np.sin(0.35)
        return np.where((abs(across) < 200) & (abs(down) < 200), pixels, np.nan)
    result, _, _, _ = placed(tmp_path, send(tmp_path / "sent.tif", change=corners))
    assert result.valid_share > 0.97 and result.sea_area_km2 == pytest.approx(256, rel=0.03)

def test_a_hole_in_the_image_is_missing_sea(tmp_path):
    def hole(pixels):
        pixels[200:400, 200:400] = np.nan
        return pixels
    result, level, _, _ = placed(tmp_path, send(tmp_path / "sent.tif", change=hole))
    assert result.valid_share == pytest.approx(1 - 64 / 625, abs=0.02) and (level == 0).any()

@pytest.mark.parametrize("values,nodata,empty,missing", [
    ("power", None, 0, True), ("amplitude", None, 0, True), ("power", -9999, 0, False), ("power", -9999, -9999, True),
    ("db", -9999, -9999, True), ("db", None, np.nan, True)])
def test_which_pixels_hold_no_data(tmp_path, values, nodata, empty, missing):
    def stripe(pixels):
        pixels[300:350] = empty
        return pixels
    told = send(tmp_path / "sent.tif", values=values, nodata=nodata, change=stripe)
    _, level, profile, _ = placed(tmp_path, told)
    row = int((profile["transform"].f - (TOP - 325 * 40)) / 40)
    assert (level[row, 100:400] == (0 if missing else 1)).all()       # 1 is the darkest

def test_land_is_left_out(tmp_path):
    result, level, profile, _ = placed(tmp_path, send(tmp_path / "sent.tif", Affine(40, 0, 490_000, 0, -40, 4_850_000), (1000, 1000)))
    assert 25 < result.sea_area_km2 < 1500 and (level == 0).mean() > 0.05 and result.valid_share > 0.98

def test_the_outline_leads_to_the_same_sea(tmp_path):
    result, _, _, _ = placed(tmp_path, send(tmp_path / "sent.tif"))
    assert result.footprint["type"] == "Polygon" and len(result.footprint["coordinates"][0]) < 40
    assert sea_part(result.footprint).area_km2 == result.sea_area_km2

def test_the_file_says_what_it_holds(tmp_path):
    told = send(tmp_path / "sent.tif")
    place_on_grid(tmp_path / "sent.tif", tmp_path / "grid.tif", image_id="kazsar-1_x", polarisation="HH", **told)
    with rasterio.open(tmp_path / "grid.tif") as file:
        assert file.descriptions == ("HH",) and file.tags()["IMAGE_ID"] == "kazsar-1_x"
        assert file.tags()["ENCODING"] == "dB = value / 500 - 60, 0 = no data"

def test_another_band_can_be_read(tmp_path):
    with rasterio.open(tmp_path / "sent.tif", "w", driver="GTiff", width=625, height=625, count=2, dtype="float32",
                       crs=CRS, transform=Affine(40, 0, LEFT, 0, -40, TOP)) as file:
        file.write(np.full((625, 625), -30, np.float32), 1)
        file.write(np.full((625, 625), -15, np.float32), 2)
    _, level, _, _ = placed(tmp_path, dict(values="db", factor=1.0, band=2))
    assert np.median(level[level > 0]) == 22_500
    assert "has 2 bands" in refusal(tmp_path, dict(values="db", factor=1.0, band=3))

# ------------------------------------------------------------------ what is refused
def test_other_files_are_not_opened(tmp_path):
    told = send(tmp_path / "real.tif")
    (tmp_path / "sent.tif").write_text(
        f"<VRTDataset rasterXSize='625' rasterYSize='625'><SRS>{CRS}</SRS><GeoTransform>{LEFT},40,0,{TOP},0,-40</GeoTransform>"
        f"<VRTRasterBand dataType='Float32' band='1'><SimpleSource><SourceFilename>{tmp_path}/real.tif</SourceFilename>"
        "</SimpleSource></VRTRasterBand></VRTDataset>")
    assert "not a GeoTIFF" in refusal(tmp_path, told)
    (tmp_path / "sent.tif").write_bytes(b"\x89PNG\r\n\x1a\n and so on")
    assert "not a GeoTIFF" in refusal(tmp_path, told)

def test_a_file_that_was_cut_off(tmp_path):
    told = send(tmp_path / "sent.tif", compress="deflate", tiled=True)
    whole = (tmp_path / "sent.tif").read_bytes()
    (tmp_path / "sent.tif").write_bytes(whole[:len(whole) // 2])
    assert "GeoTIFF" in refusal(tmp_path, told)

def test_an_image_without_a_place(tmp_path):
    with rasterio.open(tmp_path / "sent.tif", "w", driver="GTiff", width=625, height=625, count=1, dtype="float32") as file:
        file.write(np.full((625, 625), -18, np.float32), 1)
    assert "does not say where it lies" in refusal(tmp_path, dict(values="db", factor=1.0))

def test_photos(tmp_path):
    with rasterio.open(tmp_path / "sent.tif", "w", driver="GTiff", width=625, height=625, count=3, dtype="uint8",
                       photometric="RGB", crs=CRS, transform=Affine(40, 0, LEFT, 0, -40, TOP)) as file:
        assert file.colorinterp[0] == ColorInterp.red
    assert "colour photo" in refusal(tmp_path, dict(values="power", factor=1.0))

def test_numbers_with_a_phase(tmp_path):
    with rasterio.open(tmp_path / "sent.tif", "w", driver="GTiff", width=625, height=625, count=1, dtype="complex64",
                       crs=CRS, transform=Affine(40, 0, LEFT, 0, -40, TOP)) as file:
        file.write(np.ones((625, 625), np.complex64), 1)
    assert "phase" in refusal(tmp_path, dict(values="power", factor=1.0))

def test_pixels_that_are_too_large(tmp_path):
    assert "larger than 100 m" in refusal(tmp_path, send(tmp_path / "sent.tif", Affine(120, 0, LEFT, 0, -120, TOP), (208, 208)))

@pytest.mark.parametrize("x,y", [(1_900_000, 4_790_000), (440_000, 1_000_000), (260_000, 5_600_000)])
def test_another_part_of_the_world(tmp_path, x, y):
    reason = refusal(tmp_path, send(tmp_path / "sent.tif", Affine(40, 0, x, 0, -40, y)))
    assert "less than 25 km2 of the watched sea" in reason and " N, " in reason

def test_an_image_that_is_too_small(tmp_path):
    assert "less than 25 km2" in refusal(tmp_path, send(tmp_path / "sent.tif", size=(120, 120)))

def test_an_image_without_data(tmp_path):
    told = send(tmp_path / "sent.tif", change=lambda pixels: np.full_like(pixels, np.nan))
    assert "no data" in refusal(tmp_path, told)

@pytest.mark.parametrize("values,factor", [("amplitude", 1.0), ("power", 1.0), ("db", 1.0)])
def test_numbers_that_are_not_calibrated(tmp_path, values, factor):
    send(tmp_path / "sent.tif", values="amplitude", factor=1.23e-6)       # around 100
    reason = refusal(tmp_path, dict(values=values, factor=factor))
    assert "do not look calibrated" in reason and "`values` and `factor`" in reason

def test_a_small_file_with_too_many_pixels(tmp_path):
    with rasterio.open(tmp_path / "sent.tif", "w", driver="GTiff", width=100_000, height=100_000, count=1, dtype="uint8",
                       crs=CRS, transform=Affine(1, 0, LEFT, 0, -1, TOP), sparse_ok=True, tiled=True, bigtiff="yes"):
        pass
    assert "pixels" in refusal(tmp_path, dict(values="amplitude", factor=1.0))

def test_a_file_with_huge_tiles(tmp_path):
    with rasterio.open(tmp_path / "sent.tif", "w", driver="GTiff", width=20_000, height=20_000, count=1, dtype="uint8",
                       crs=CRS, transform=Affine(1, 0, LEFT, 0, -1, TOP), sparse_ok=True, tiled=True, blockxsize=16_000, blockysize=16_000):
        pass
    assert "tiles" in refusal(tmp_path, dict(values="amplitude", factor=1.0))

def test_memory_of_a_large_image(tmp_path):
    """As large as a wide image of ICEYE: 20,000 by 18,000 pixels of 6 m, with only control points."""
    place = Affine(6, 0, 400_000, 0, -6, 4_800_000)
    points = [GroundControlPoint(row, column, *(place @ (column, row)))
              for row in range(0, 18_001, 3000) for column in range(0, 20_001, 4000)]
    with rasterio.open(tmp_path / "sent.tif", "w", driver="GTiff", width=20_000, height=18_000, count=1, dtype="uint16",
                       crs=CRS, gcps=points, tiled=True, blockxsize=512, blockysize=512) as file:
        for row in range(0, 18_000, 512):
            lines = min(512, 18_000 - row)
            file.write(np.full((lines, 20_000), 114, np.uint16), 1, window=Window(0, row, 20_000, lines))
    program = textwrap.dedent("""
        import re, sys
        from pathlib import Path
        from src.images.received import place_on_grid
        folder = Path(sys.argv[1])
        result = place_on_grid(folder / "sent.tif", folder / "grid.tif", image_id="A", polarisation="VV",
                               values="amplitude", factor=1.23e-6)
        print(result.valid_share, int(re.search(r"VmHWM:\\s+(\\d+)", Path("/proc/self/status").read_text())[1]) // 1024)
        """)
    done = subprocess.run([sys.executable, "-c", program, str(tmp_path)], capture_output=True, text=True,
                          cwd=Path(__file__).resolve().parents[1])
    assert done.returncode == 0, done.stderr
    share, megabytes = done.stdout.split()
    assert float(share) > 0.98 and int(megabytes) < 700
