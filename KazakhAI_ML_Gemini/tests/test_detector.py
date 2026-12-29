import numpy as np
import pytest
from affine import Affine

from src.detection.detector import DETECTOR, brightness_of, find_patches, was_tested_on

PLACE = Affine(40, 0, 400_000, 0, -40, 4_700_000)     # a real place on the 40 m grid of the images
KM = 25                                                # pixels of 40 m in a kilometre

def levels(db):
    return np.clip(np.round((np.asarray(db) + 60) * 500), 1, 65535).astype(np.uint16)

class Sea:
    """A made sea with the grain of a real radar image. `db` can be darkened before looking."""
    def __init__(self, km=40, db=-18.0, seed=1):
        self.db = np.full((km * KM, km * KM), db)
        self.grain = 10 * np.log10(np.random.default_rng(seed).gamma(14, 1 / 14, self.db.shape))
        half = (km * KM // 2,) * 2
        self.shore, self.wind, self.ice = np.zeros(half, bool), np.full(half, 6.0), np.zeros(half)
        self.no_data = np.zeros(self.db.shape, bool)
    def darken(self, top, left, height, width, by):
        """Makes a rectangle darker. Places and sizes are in kilometres."""
        self.db[self.part(top, left, height, width, KM)] -= by
        return self
    @staticmethod
    def part(top, left, height, width, scale=KM / 2):
        return (slice(round(top * scale), round((top + height) * scale)),
                slice(round(left * scale), round((left + width) * scale)))
    def look(self, **options):
        vv = np.where(self.no_data, 0, levels(self.db + self.grain)).astype(np.uint16)
        return find_patches(*brightness_of(vv), self.shore, self.wind.astype(np.float32), self.ice.astype(np.float32), PLACE, **options)
    def chance(self, *places):
        """What a network could say: 0.9 in these places and 0.05 elsewhere."""
        result = np.full(self.shore.shape, 0.05, np.float32)
        for place in places:
            result[self.part(*place)] = 0.9
        return result

def line(**options):
    return Sea(**options).darken(10, 20, 20, 0.8, by=5)

def test_dark_line_is_outlined():
    found = line().look()
    assert len(found.patches) == 1
    patch = found.patches[0]
    assert patch.area_km2 == pytest.approx(16, rel=0.25)
    assert patch.length_km == pytest.approx(20, abs=1)
    assert 3 < patch.contrast_db < 5.5
    assert patch.wind_ms == pytest.approx(6)
    assert found.checkable_share == pytest.approx(1, abs=0.01)
    assert (found.wind_low_ms, found.wind_high_ms) == (6, 6)
    assert DETECTOR == "dark-patch-3"

def test_outline_is_where_the_line_is():
    patch = line().look().patches[0]
    assert patch.outline["type"] == "MultiPolygon"
    points = np.array([point for polygon in patch.outline["coordinates"] for point in polygon[0]])
    # The line begins 20 km east and 10 km south of the corner of the image.
    assert points[:, 0].min() == pytest.approx(420_000, abs=250) and points[:, 0].max() == pytest.approx(420_800, abs=250)
    assert points[:, 1].max() == pytest.approx(4_690_000, abs=250) and points[:, 1].min() == pytest.approx(4_670_000, abs=250)

@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("db", [-12.0, -18.0, -24.0])
def test_quiet_sea_has_no_patches(db, seed):
    found = Sea(db=db, seed=seed).look()
    assert found.patches == [] and found.checkable_share > 0.99

def test_slowly_changing_brightness_is_not_a_patch():
    sea = Sea()
    sea.db -= np.linspace(0, 10, sea.db.shape[1])          # radar is brighter close to the satellite
    assert sea.look().patches == []

def test_small_patch_is_left_out():
    assert Sea().darken(20, 20, 0.7, 0.7, by=6).look().patches == []
    assert len(Sea().darken(20, 20, 1.6, 1.6, by=6).look().patches) == 1

def test_faint_patch_is_left_out():
    assert Sea().darken(20, 20, 3, 3, by=1).look().patches == []
    # Weather fronts and waves below the surface make many patches like this one, with a dark point here and there.
    faint = Sea().darken(20, 20, 3, 3, by=2.1).darken(21, 21, 0.5, 0.5, by=2).look()
    assert faint.patches == [] and faint.checkable_share > 0.99
    assert len(Sea().darken(20, 20, 3, 3, by=3.1).look().patches) == 1

def test_patch_beside_new_dry_land_is_shore():
    """The sea falls, so there is land that the map of 2021 shows as sea. It is bright, and the
    water behind it is dark because no wind reaches it."""
    sea = line().darken(14, 21, 2, 1.5, by=-8)              # 3 km2 of land, 200 m from the dark line
    found = sea.look()
    assert found.patches == []
    assert found.left_out["shore"] == pytest.approx(16 / 1600, abs=0.004)
    assert found.checkable_share + sum(found.left_out.values()) == pytest.approx(1)

@pytest.mark.parametrize("top,left,height,width", [
    (14, 20.9, 0.5, 0.5),                                   # a ship or a platform with its echoes
    (14, 22.5, 2, 1.5)])                                    # land 1.7 km away
def test_patch_beside_a_ship_or_far_from_land_stays(top, left, height, width):
    assert len(line().darken(top, left, height, width, by=-8).look().patches) == 1

def test_points_without_any_signal_are_dark_and_not_missing():
    sea = Sea().darken(10, 20, 20, 0.8, by=100)            # level 1, the lowest there is
    assert [p.area_km2 for p in sea.look().patches] == [pytest.approx(16, rel=0.25)]

def test_places_without_data_are_not_dark():
    sea = Sea()
    sea.no_data[sea.part(10, 20, 20, 0.8, KM)] = True      # level 0
    found = sea.look()
    assert found.patches == [] and found.checkable_share > 0.99

def test_an_image_without_any_data():
    sea = Sea(km=4)
    sea.no_data[:] = True
    found = sea.look()
    assert found.patches == [] and found.checkable_share == 0

@pytest.mark.parametrize("height,width,by", [(30, 30, 16), (20, 8, 5), (7, 7, 5)])
def test_large_calm_area_is_left_out(height, width, by):
    found = Sea(km=60).darken(15, 15, height, width, by=by).look()
    assert found.patches == []
    assert found.left_out["calm_water"] == pytest.approx(height * width / 60 ** 2, abs=0.01)
    assert found.checkable_share == pytest.approx(1 - height * width / 60 ** 2, abs=0.01)

@pytest.mark.parametrize("height,width,by", [(20, 3, 5), (20, 5, 5), (20, 5, 10), (5.5, 5.5, 5), (50, 5.4, 5)])
def test_wide_slick_is_found(height, width, by):
    """The largest spills matter most, up to 6 km wide and 300 km2."""
    found = Sea(km=60).darken(5, 25, height, width, by=by).look()
    assert [patch.area_km2 for patch in found.patches] == [pytest.approx(height * width, rel=0.1)]
    assert found.checkable_share > 0.9

def test_patch_among_many_others_is_calm_water():
    sea = Sea()
    for top in range(1, 39, 3):
        for left in range(1, 39, 3):
            sea.darken(top, left, 1.4, 1.4, by=6)
    found = sea.look()
    assert found.patches == [] and found.left_out["calm_water"] > 0.05

@pytest.mark.parametrize("reason,change", [
    ("shore", lambda sea, part: sea.shore.__setitem__(part, True)),
    ("ice", lambda sea, part: sea.ice.__setitem__(part, 0.15)),
    ("wind", lambda sea, part: sea.wind.__setitem__(part, 1.9)),
    ("wind", lambda sea, part: sea.wind.__setitem__(part, 12.1))])
def test_places_nobody_can_judge_are_left_out_and_counted(reason, change):
    sea = line()
    change(sea, sea.part(5, 15, 30, 10))
    found = sea.look()
    assert found.patches == []
    assert found.left_out[reason] == pytest.approx(300 / 1600, abs=0.01)
    assert found.checkable_share == pytest.approx(1 - 300 / 1600, abs=0.01)

def test_good_limits_are_still_checked():
    sea = line()
    sea.wind[:], sea.ice[:] = 2.0, 0.149
    assert len(sea.look().patches) == 1
    sea.wind[:] = 12.0
    assert len(sea.look().patches) == 1

def test_patch_that_is_mostly_in_good_sea_stays():
    sea = line()
    sea.ice[sea.part(0, 0, 18, 40)] = 0.9                  # 8 of its 20 km
    assert len(sea.look().patches) == 1
    sea.ice[sea.part(0, 0, 22, 40)] = 0.9                  # 12 of its 20 km
    assert sea.look().patches == []

def test_shares_add_up_and_nothing_is_counted_twice():
    sea = line()
    for mask, value in ((sea.shore, True), (sea.ice, 0.9), (sea.wind, 1.0)):
        mask[sea.part(0, 0, 10, 40)] = value
    found = sea.look()
    assert set(found.left_out) == {"shore", "ice", "wind", "calm_water"}
    assert found.left_out["shore"] == pytest.approx(0.25, abs=0.01)
    assert found.left_out["ice"] == found.left_out["wind"] == 0
    assert found.checkable_share + sum(found.left_out.values()) == pytest.approx(1)

def test_score_sorts_the_list():
    sea = Sea(km=60).darken(10, 10, 25, 0.8, by=6).darken(40, 40, 2, 2, by=3.6)
    patches = sea.look().patches
    assert len(patches) == 2
    assert patches[0].length_km > 20                        # the long dark line comes first
    assert 100 >= patches[0].score > patches[1].score >= 0
    assert all(isinstance(p.score, int) for p in patches)
    sea.wind[:] = 2.1                                       # hardly enough wind to see anything
    assert sea.look().patches[0].score < patches[0].score

def test_same_image_gives_the_same_answer():
    assert line().look() == line().look()

def test_odd_number_of_rows():
    sea = line()
    sea.db, sea.grain, sea.no_data = sea.db[:-1, :-1], sea.grain[:-1, :-1], sea.no_data[:-1, :-1]
    sea.shore, sea.wind, sea.ice = (a[:-1, :-1] for a in (sea.shore, sea.wind, sea.ice))
    assert len(sea.look().patches) == 1

@pytest.mark.parametrize("platform,tested", [("sentinel-1a", True), ("sentinel-1d", True), ("kazsar-1", False), ("sentinel-2a", False),
                                             ("sentinel-10", False), ("my-sentinel-1a", False)])
def test_which_satellites_the_detector_was_tested_on(platform, tested):
    assert was_tested_on(platform) is tested


def test_with_a_network_its_marks_are_the_patches():
    sea = Sea().darken(10, 5, 20, 0.8, by=5).darken(5, 20, 9, 9, by=1)
    found = sea.look(chance=sea.chance((5, 20, 9, 9)), chance_from=0.5)     # it does not take the dark line for oil
    (patch,) = found.patches                                                # but this place, too faint and wide for the rules
    assert patch.area_km2 == pytest.approx(81, rel=0.05) and patch.score == 90
    assert patch.contrast_db == pytest.approx(1, abs=0.6)
    assert found.checkable_share > 0.99

def test_small_or_unsure_marks_of_a_network_are_left_out():
    sea = Sea()
    assert sea.look(chance=sea.chance((5, 20, 0.7, 0.7)), chance_from=0.5).patches == []
    assert sea.look(chance=sea.chance((5, 20, 5, 5)), chance_from=0.95).patches == []

@pytest.mark.parametrize("reason, change", [("ice", lambda sea: sea.ice.fill(1)), ("wind", lambda sea: sea.wind.fill(1)),
                                            ("shore", lambda sea: sea.shore.fill(True))])
def test_a_network_does_not_judge_where_nobody_can(reason, change):
    sea = Sea()
    change(sea)
    found = sea.look(chance=sea.chance((5, 20, 5, 5)), chance_from=0.5)
    assert found.patches == [] and found.left_out[reason] == pytest.approx(1)
