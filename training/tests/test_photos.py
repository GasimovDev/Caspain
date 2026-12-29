import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "photos"))
torch = pytest.importorskip("torch")
import train  # noqa: E402
from data import NOT_OIL, UNKNOWN  # noqa: E402
from model import KINDS  # noqa: E402

WEIGHT = torch.ones(len(KINDS))


def says(kind, tiles=1):
    scores = torch.zeros(tiles, len(KINDS), 40, 40)
    scores[:, KINDS.index(kind)] = 6
    return scores


def test_a_piece_without_oil_only_teaches_what_is_not_oil():
    pieces = torch.full((1, 40, 40), NOT_OIL)
    assert train.loss_of(says("oil"), pieces, WEIGHT) > 5
    assert max(train.loss_of(says(kind), pieces, WEIGHT) for kind in KINDS if kind != "oil") < 0.02


def test_a_small_wrong_place_in_such_a_piece_counts():
    scores = says("water")
    scores[0, KINDS.index("oil"), :8, :10] = 12
    assert train.loss_of(scores, torch.full((1, 40, 40), NOT_OIL), WEIGHT) > 3


def test_named_tiles_count_the_same_with_and_without_such_pieces():
    kinds = torch.full((2, 40, 40), UNKNOWN)
    kinds[0, :20], kinds[1] = KINDS.index("mud"), NOT_OIL
    alone = train.loss_of(says("water"), kinds[:1], WEIGHT)
    assert train.loss_of(says("water", 2), kinds, WEIGHT) == pytest.approx(float(alone), abs=0.02)
