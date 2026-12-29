import pytest

from src.area.outlines import overlap


def square(lon, lat, side=0.1):
    return {"type": "Polygon", "coordinates": [[[lon, lat], [lon + side, lat], [lon + side, lat + side], [lon, lat + side],
                                                [lon, lat]]]}


HERE = square(51.0, 42.0)


@pytest.mark.parametrize("other, expected", [
    (HERE, True), (square(51.05, 42.05), True), (square(51.02, 42.02, 0.01), True),
    (square(51.2, 42.0), False), (square(49.0, 40.0), False), (square(51.11, 42.0), False)])
def test_outlines_that_touch(other, expected):
    assert overlap(HERE, other) is expected and overlap(other, HERE) is expected


def test_a_distance_is_allowed():
    beside = square(51.12, 42.0)            # 1.7 km to the east
    assert not overlap(HERE, beside) and not overlap(HERE, beside, 1000) and overlap(HERE, beside, 3000)


def test_boxes_that_touch_are_not_enough():
    corner = {"type": "Polygon", "coordinates": [[[51.0, 42.0], [51.4, 42.0], [51.0, 42.4], [51.0, 42.0]]]}
    assert not overlap(corner, square(51.3, 42.3, 0.08))
