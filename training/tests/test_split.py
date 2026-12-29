import csv
from pathlib import Path

import numpy as np
import pytest

from split import APART_KM, EARTH_KM, KINDS, LISTS, groups, share_out

RADAR = Path(__file__).parent.parent / "sets" / "radar.csv"


def test_near_places_are_one_group_and_far_ones_are_not():
    group = groups([(50.0, 42.0), (50.1, 42.0), (55.0, 42.0)])
    assert group[0] == group[1] != group[2]


def test_a_chain_of_near_places_is_one_group():
    chain = [(50.0 + 0.2 * step, 42.0) for step in range(6)]    # 16 km from one to the next, 80 km in all
    assert len(set(groups(chain))) == 1


def test_no_group_is_in_two_lists_and_every_list_gets_every_kind():
    numbers = np.random.default_rng(1)
    group = numbers.integers(0, 90, 900)
    kind = numbers.choice(KINDS, 900)
    lists = np.array(share_out(group, kind))
    assert all(len(set(lists[group == number])) == 1 for number in range(90))
    for name, share in LISTS.items():
        for one in KINDS:
            assert abs((lists[kind == one] == name).mean() - share) < 0.06


def test_the_real_lists_never_share_a_place():
    rows = list(csv.DictReader(RADAR.open(encoding="utf-8")))
    assert len(rows) == 2570
    lon, lat = np.radians(np.array([[float(r["lon"]), float(r["lat"])] for r in rows])).T
    lists = np.array([r["list"] for r in rows])
    points = EARTH_KM * np.column_stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])
    for name in ("tune", "exam"):
        inside, outside = points[lists == name], points[lists != name]
        nearest = np.sqrt(((inside[:, None] - outside[None]) ** 2).sum(-1)).min()
        assert nearest > APART_KM
