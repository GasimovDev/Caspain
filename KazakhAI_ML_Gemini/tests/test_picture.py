"""The picture that a person judges a possible slick by."""
import numpy as np
import pytest
import rasterio
from rasterio.io import MemoryFile
from rasterio.warp import transform_geom

from src.detection.picture import draw
from test_check import KM, LEFT, TOP, stored  # noqa: F401  (a fixture)

pytestmark = pytest.mark.filterwarnings("ignore::rasterio.errors.NotGeoreferencedWarning")
RED, BLUE, YELLOW, NO_DATA = (255, 40, 40), (80, 160, 255), (255, 220, 0), (60, 60, 60)

def box(left, top, right, bottom):
    """An outline, given in km from the top left corner of the image."""
    x, y = [LEFT + v * 1000 for v in (left, right)], [TOP - v * 1000 for v in (top, bottom)]
    ring = [(x[0], y[0]), (x[1], y[0]), (x[1], y[1]), (x[0], y[1]), (x[0], y[0])]
    return transform_geom("EPSG:32639", "EPSG:4326", {"type": "MultiPolygon", "coordinates": [[ring]]})

def picture(stored, outline, others=()):  # noqa: F811
    path = files_path(stored)
    with rasterio.open(path) as file:
        png = draw(file, outline, list(others))
    assert png.startswith(b"\x89PNG")
    with MemoryFile(png) as memory, memory.open() as image:
        return png, image.read()

def files_path(stored):  # noqa: F811
    stored.save()
    return stored.folder / "image.tif"

def where(colours, colour):
    return np.all(colours == np.array(colour)[:, None, None], axis=0)

def halves(colours):
    width = (colours.shape[2] - 6) // 2
    return colours[:, :, :width], colours[:, :, width + 6:]

def test_plain_on_the_left_and_outlined_on_the_right(stored):  # noqa: F811
    stored.db[10 * KM:30 * KM, 20 * KM:21 * KM] -= 5
    _, colours = picture(stored, box(20, 10, 21, 30))
    assert colours.shape == (3, 500, 1006)                    # 40 km in points of 80 m, twice
    plain, outlined = halves(colours)
    assert not where(plain, RED).any()
    rows, columns = np.nonzero(where(outlined, RED))
    # The middle of the picture is that of the outline, 20.5 km and 20 km into the image.
    left, top = 20.5 - 20, 20 - 20
    assert columns.min() * 0.08 + left == pytest.approx(20, abs=0.3) and columns.max() * 0.08 + left == pytest.approx(21, abs=0.3)
    assert rows.min() * 0.08 + top == pytest.approx(10, abs=0.3) and rows.max() * 0.08 + top == pytest.approx(30, abs=0.3)
    assert not where(outlined, RED)[250, 250]                 # the patch itself stays visible
    same = ~where(outlined, RED)
    assert (plain == outlined)[:, same].all()
    line, sea = plain[0, 200:300, 248:253].mean(), plain[0, 200:300, 300:400].mean()
    assert line < sea - 60

def test_other_finds_are_blue(stored):  # noqa: F811
    _, colours = picture(stored, box(20, 10, 21, 30), [box(28, 12, 30, 15), box(300, 300, 301, 301)])
    plain, outlined = halves(colours)
    rows, columns = np.nonzero(where(outlined, BLUE))
    assert columns.min() * 0.08 + 0.5 == pytest.approx(28, abs=0.3) and rows.max() * 0.08 == pytest.approx(15, abs=0.3)
    assert not where(plain, BLUE).any()

def test_bar_is_10_km_long(stored):  # noqa: F811
    _, colours = picture(stored, box(20, 10, 21, 30))
    for half in halves(colours):
        rows, columns = np.nonzero(where(half, YELLOW))
        assert columns.max() - columns.min() + 1 == 125 and rows.min() > 450

def test_long_find_fits_into_the_picture(stored):  # noqa: F811
    stored.db = np.full((110 * KM, 40 * KM), -18.0)
    _, colours = picture(stored, box(20, 10, 21, 100))
    _, outlined = halves(colours)
    assert max(outlined.shape[1:]) <= 600
    rows, _ = np.nonzero(where(outlined, RED))
    assert 0 < rows.min() and rows.max() < outlined.shape[1] - 1
    metres = 1000 * 10 / np.count_nonzero(where(outlined, YELLOW).any(axis=0))
    assert (rows.max() - rows.min()) * metres / 1000 == pytest.approx(90, abs=2)

def test_picture_shows_120_km_at_most(stored):  # noqa: F811
    stored.db = np.full((160 * KM, 10 * KM), -18.0)
    _, colours = picture(stored, box(5, 5, 6, 155))
    bar = np.count_nonzero(where(halves(colours)[0], YELLOW).any(axis=0))
    assert colours.shape[1] * 10 / bar == pytest.approx(120, abs=2)

def test_find_at_the_edge_of_the_image(stored):  # noqa: F811
    stored.db[0:10 * KM, 0:KM] -= 5
    _, colours = picture(stored, box(0, 0, 1, 10))
    plain, _ = halves(colours)
    assert colours.shape == (3, 500, 1006)
    assert where(plain, NO_DATA)[:480, :240].all() and not where(plain, NO_DATA)[200:300, 260:].any()

def test_brighter_sea_gives_the_same_picture(stored):  # noqa: F811
    stored.db[10 * KM:30 * KM, 20 * KM:21 * KM] -= 5
    _, dark = picture(stored, box(20, 10, 21, 30))
    stored.db += 6
    (stored.folder / "images" / "radar/2025/08/image.tif").unlink()
    _, bright = picture(stored, box(20, 10, 21, 30))
    assert abs(dark.astype(int) - bright.astype(int)).max() <= 2

def test_picture_is_small(stored):  # noqa: F811
    png, _ = picture(stored, box(20, 10, 21, 30))
    assert 20_000 < len(png) < 400_000
