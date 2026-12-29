import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "radar"))
images = pytest.importorskip("images")
from score import describe, measure, regions  # noqa: E402


def test_the_images_are_halved_by_power_and_vv_comes_first():
    db = np.full((2, 4, 4), -30, np.float16)
    db[1] = -20
    db[1, 0, 0], db[1, 2:, 2:] = -10, np.nan
    small = images.halve(db)
    assert small.shape == (2, 2, 2) and small[1, 0, 0] == pytest.approx(-30, abs=0.01)
    assert small[0, 0, 0] == pytest.approx(10 * np.log10((0.1 + 3 * 0.01) / 4), abs=0.01)
    assert np.isnan(small[0, 1, 1])


def test_an_image_of_another_height_is_cut_or_filled():
    high, low = np.ones((2, 537, 512), np.float16), np.ones((2, 511, 512), np.float16)
    assert images.square(high).shape == (2, 512, 512) and (images.square(high) == 1).all()
    assert np.isnan(images.square(low)[:, 511]).all() and (images.square(low)[:, :511] == 1).all()


def square(row, side):
    marked = np.zeros((256, 256), bool)
    marked[row:row + side, 20:20 + side] = True
    return marked


def test_small_marks_do_not_count():
    marked = regions(np.stack([square(10, 12) | square(100, 13)]))      # 0.9 and 1.1 km2
    assert (marked[0] == square(100, 13)).all()


def test_finds_are_counted_by_image():
    oil = np.stack([square(10, 40), square(10, 40), square(10, 5), square(0, 0), square(0, 0), square(0, 0)])
    marked = np.stack([square(10, 13), square(200, 20), square(0, 0), square(50, 20), square(0, 0), square(0, 0)])
    kinds = np.array(["oil", "oil", "oil", "lookalike", "lookalike", "plain"])
    result = measure(marked, oil, kinds)
    assert result["images_with_oil"] == 2                               # the third has less than 1 km2
    assert (result["found"], result["alarm_lookalike"], result["alarm_plain"]) == (0.5, 0.5, 0)
    assert result["area_found"] == pytest.approx(169 / 3200) and result["area_right"] == pytest.approx(169 / 569)
    assert "oil found in 50%" in describe(marked, oil, kinds)
