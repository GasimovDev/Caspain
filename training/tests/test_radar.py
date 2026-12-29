import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "radar"))
images = pytest.importorskip("images")
from score import agreement, describe, measure, regions  # noqa: E402
from train import with_slick  # noqa: E402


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


def test_the_network_agrees_with_a_find_if_it_marks_enough_of_it():
    rules, network, oil = (np.zeros((1, 20, 20), bool) for _ in range(3))
    rules[0, 0:5, 0:10] = rules[0, 10:15, 0:10] = rules[0, 0:5, 12:20] = True       # two on oil, one not
    oil[0, :5, 2:10] = oil[0, 10:15, 0:10] = True
    network[0, 0, 0:10] = network[0, 10, 0:9] = network[0, 0:5, 12:20] = True       # 20%, 18% and all of them
    assert agreement(rules, network, oil, 0.2) == {"right": (1, 2), "wrong": (1, 1)}


def test_a_slick_from_a_public_image_can_lie_in_an_ordinary_one():
    """Otherwise the network learns that images of the Caspian never have oil, whatever they show."""
    random = np.random.default_rng(3)
    side = 64
    source = np.stack([random.normal(-14, 1, (side, side)), random.normal(-22, 1, (side, side))]).astype(np.float32)
    slick = np.zeros((side, side), bool)
    slick[20:40, 10:50] = True
    source[:, slick] -= np.array([[8], [3]])
    sea = np.stack([random.normal(-20, 1, (side, side)), random.normal(-28, 1, (side, side))]).astype(np.float32)
    known = np.ones((side, side), bool)
    known[:, 40:] = False
    result, oil = with_slick(sea, known, source, slick, np.ones_like(slick))
    assert (oil == (slick & known)).all()
    assert (result[:, ~oil] == sea[:, ~oil]).all()                      # the rest stays as it was
    darker = (sea - result)[:, oil].mean(axis=1)
    assert darker == pytest.approx([8, 3], abs=1)
    assert result[0, oil].std() == pytest.approx(1, abs=0.4)            # and the slick has the grain of its new image
