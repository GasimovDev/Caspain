"""Finds in a colour photo. The network here is a simple rule, so that we know what it must say."""

from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pytest
import rasterio
from rasterio.io import MemoryFile
from rasterio.warp import transform_geom
from rasterio.windows import Window
from scipy import ndimage

from src.area.area import sea_mask
from src.detection import photo as looking
from src.detection.kind import likely_type
from src.detection.network import Network
from src.detection.photo import check_photo, look_through, view
from src.images.sentinel2 import BANDS, Details, Photo, scene_from, watched_tiles

pytestmark = pytest.mark.filterwarnings("ignore::rasterio.errors.NotGeoreferencedWarning")
SCENE = scene_from("S2B_MSIL1C_20260713T072619_N0512_R049_T39TWE_20260713T092239")
DETAILS = Details("", "EPSG:32639", 499980, 4500000, 0, 23, 138, 5, 0)
SIDE = 750                          # pixels of 20 m: 15 km
LEFT, TOP = 460_000, 4_500_000      # open sea off Baku
BOUNDS = (LEFT, TOP - SIDE * 20, LEFT + SIDE * 20, TOP)
KINDS = ("water", "oil", "algae", "mud", "floating", "solid", "cloud")
SEA = 0.02
PLACE = (slice(200, 300), slice(300, 350))      # 2 by 1 km


class Rule:
    """Says a kind with 90% where the band with the same number is bright, and water elsewhere."""

    def get_inputs(self):
        return [SimpleNamespace(name="image", shape=[1, len(BANDS), None, None])]

    def run(self, _, asked):
        (image,), = asked.values()
        assert np.isfinite(image).all()
        answer = np.full((len(KINDS), *image.shape[1:]), 0.01, np.float32)
        for number in range(1, len(KINDS)):
            answer[number][image[number] > 0.2] = 0.9
        answer[0] = 1 - answer[1:].sum(axis=0)
        return [answer[None]]


NETWORK = Network("photo-net-9", KINDS, {"oil_from": "0.8", "algae_from": "0.5"}, Rule())


def photo(clear=None, bounds=BOUNDS, **places):
    """A clean sea with other kinds in some places."""
    shape = round((bounds[3] - bounds[1]) / 20), round((bounds[2] - bounds[0]) / 20)
    light = np.full((len(BANDS), *shape), SEA)
    for name, where in places.items():
        light[KINDS.index(name)][where] = 0.5

    return Photo(np.round(light * 10000 + 1000).astype(np.uint16), np.ones(shape, bool) if clear is None else clear,
                 bounds, 20, SCENE, DETAILS)


@pytest.fixture
def look(tmp_path):
    def one(taken, network=NETWORK):
        return look_through(taken, network, tmp_path / "kinds.tif")
    one.file = tmp_path / "kinds.tif"
    return one


def test_the_test_photo_lies_in_the_watched_sea():
    assert sea_mask(BOUNDS).mean() > 0.99


@pytest.mark.parametrize("name, kind", [("oil", "oil"), ("algae", "algae")])
def test_a_find_has_a_place_a_size_and_a_type(look, name, kind):
    result = look(photo(**{name: PLACE}))
    find, = result.patches
    assert (result.result, result.detector, result.checkable_share) == ("possible_slicks", "photo-net-9", 1.0)
    assert (find.likely_type, find.type_confidence, find.score) == (kind, "medium", 90)
    assert find.area_km2 == pytest.approx(2, abs=0.05) and find.length_km == pytest.approx(5 ** 0.5, abs=0.1)
    assert find.contrast_db is None and find.wind_ms is None
    assert find.type_reasons == [f"The colour photo of 13 July, 07:26 UTC shows {kind} on 100% of this place."]
    shape = rasterio.features.bounds(transform_geom("EPSG:4326", "EPSG:32639", find.outline))
    assert shape == pytest.approx((LEFT + 6000, TOP - 6000, LEFT + 7000, TOP - 4000), abs=5)
    (x,), (y,) = rasterio.warp.transform("EPSG:4326", "EPSG:32639", [find.centre_lon], [find.centre_lat])
    assert (x, y) == pytest.approx((LEFT + 6500, TOP - 5000), abs=5)


@pytest.mark.parametrize("name", ["mud", "floating", "solid", "water"])
def test_other_kinds_are_no_find(look, name):
    result = look(photo(**{name: PLACE}))
    assert result.patches == [] and result.result == "nothing_found"


def test_beyond_the_track_the_network_gets_ordinary_sea(look):
    """Expected: a piece that is mostly outside the track of the satellite is not judged by an invented colour.
    With one, the network took the whole sea of such a piece for oil on two photos of Oil Rocks."""
    class Keeps(Rule):
        given = []

        def run(self, _, asked):
            self.given.append(asked["image"][0])
            return super().run(_, asked)

    taken = photo()
    taken.stored[:, :, 300:] = 0
    taken.stored[0, :, :100] = 6000                 # a bright cloud, which does not count as sea
    taken.clear[:, 300:] = taken.clear[:, :100] = False
    look(taken, replace(NETWORK, session=Keeps()))
    image = Keeps.given[0]
    assert image[:, 200, 350] == pytest.approx(image[:, 200, 200], abs=1e-6)
    assert image[0, 200, 50] > 0.3                  # what was seen stays as it was


def test_plants_in_the_shallow_north_are_no_bloom(look):
    """Expected: where the water is muddy on most days, plants grow on the bottom. They are no find, but the photo still shows them."""
    north = (480_000, 5_100_000, 480_000 + SIDE * 20, 5_100_000 + SIDE * 20)
    assert sea_mask(north).mean() > 0.99
    assert look(photo(bounds=north, algae=PLACE)).patches == []
    with rasterio.open(look.file) as file:
        assert view(file, SCENE.captured_at, np.ones((50, 25), bool), Window(150, 100, 25, 50)).shares["algae"] == 1
    assert [find.likely_type for find in look(photo(bounds=north, oil=PLACE)).patches] == ["oil"]


def test_a_place_the_network_calls_cloud_was_not_seen(look):
    result = look(photo(cloud=PLACE))
    assert result.patches == []
    assert result.checkable_share == pytest.approx(1 - 5000 / SIDE ** 2, abs=0.002)
    assert result.left_out["clouds"] == pytest.approx(5000 / SIDE ** 2, abs=0.002)


def test_a_chance_under_the_limit_is_no_find(look):
    careful = replace(NETWORK, notes={"oil_from": "0.95", "algae_from": "0.5"})
    assert look(photo(oil=PLACE), careful).patches == []
    assert look(photo(oil=PLACE), replace(NETWORK, notes={})).patches == []


@pytest.mark.parametrize("notes", [{"oil_from": "0.95", "algae_from": "0.5"}, {"algae_from": "0.5"}])
def test_oil_under_the_limit_is_no_evidence_either(look, notes):
    """Expected: a photo that is not sure enough to make a find does not make a find of radar surer."""
    look(photo(oil=PLACE, algae=(slice(500, 600), slice(300, 350))), replace(NETWORK, notes=notes))
    with rasterio.open(look.file) as file:
        inside = np.ones((50, 25), bool)
        seen = view(file, SCENE.captured_at, inside, Window(150, 100, 25, 50))
        assert seen.seen_share == 1 and not any(seen.shares.values())
        assert likely_type("radar", seen).confidence == "low"
        assert view(file, SCENE.captured_at, inside, Window(150, 250, 25, 50)).shares["algae"] == 1


def test_small_places_and_single_pixels_are_no_find(look):
    noise = np.zeros((SIDE, SIDE), bool)
    noise[::3, ::3] = True
    assert look(photo(oil=noise)).patches == []
    assert look(photo(oil=(slice(200, 240), slice(300, 340)))).patches == []       # 0.64 km2


def test_pieces_close_together_are_one_find(look):
    pieces = np.zeros((SIDE, SIDE), bool)
    pieces[200:260, 300:350] = pieces[270:330, 300:350] = True        # 200 m apart, 1.2 km2 each
    pieces[600:660, 300:350] = True
    finds = look(photo(oil=pieces)).patches
    assert sorted(find.area_km2 for find in finds) == [pytest.approx(1.2, abs=0.03), pytest.approx(2.4, abs=0.05)]


def test_under_clouds_and_near_the_shore_nothing_is_found(look):
    clear = np.ones((SIDE, SIDE), bool)
    clear[:400] = False
    result = look(photo(clear, oil=PLACE))
    assert result.patches == [] and result.checkable_share == pytest.approx(350 / 750, abs=0.01)
    assert look(photo(np.zeros((SIDE, SIDE), bool), oil=PLACE)).result == "not_reliable"

    near = (415_000, 4_490_000, 430_000, 4_505_000)                   # the coast north of Baku
    sea = sea_mask(near).repeat(2, 0).repeat(2, 1)
    assert 0.1 < sea.mean() < 0.95
    result = look(photo(bounds=near, oil=np.ones(sea.shape, bool)))
    assert result.left_out["shore"] > 0.02
    with rasterio.open(look.file) as file:
        kinds = file.read(1).repeat(2, 0).repeat(2, 1)
    assert not kinds[~sea].any()
    assert not kinds[ndimage.distance_transform_edt(sea) * 20 < 300].any()


def test_the_picture_shows_the_place_twice(look):
    find, = look(photo(oil=PLACE)).patches
    with MemoryFile(find.picture) as memory, memory.open() as image:
        colours = image.read()
    height, width = colours.shape[1:]
    left, right = colours[:, :, :(width - 6) // 2], colours[:, :, (width - 6) // 2 + 6:]
    red = np.all(right == np.array((255, 40, 40))[:, None, None], axis=0)
    assert height >= 500 and red.any() and not np.all(left == np.array((255, 40, 40))[:, None, None], axis=0).any()
    assert not red[height // 2, right.shape[2] // 2]                  # the place itself stays visible


def test_the_picture_of_a_find_at_the_side_keeps_its_size(look):
    """Expected: the yellow bar stays 10 km long, 500 pixels of 20 m."""
    find, = look(photo(oil=(slice(600, 750), slice(0, 50)))).patches
    with MemoryFile(find.picture) as memory, memory.open() as image:
        colours = image.read()
    half = colours[:, :, :(colours.shape[2] - 6) // 2]
    assert half.shape[1:] == (600, 600)
    assert np.all(half == np.array((255, 220, 0))[:, None, None], axis=0).any(axis=0).sum() == 500


def test_the_small_map_shows_what_was_seen_where(look):
    taken = photo(oil=PLACE, mud=(slice(500, 600), slice(300, 350)), cloud=(slice(400, 450), slice(0, 100)))
    look(taken)
    with rasterio.open(look.file) as file:
        assert file.res == (40, 40) and file.bounds == BOUNDS and file.tags()["IMAGE_ID"] == SCENE.photo_id
        inside = np.ones((50, 25), bool)
        seen = view(file, SCENE.captured_at, inside, Window(150, 100, 25, 50))
        assert seen.seen_share == 1 and seen.shares["oil"] == 1 and seen.shares["water"] == 0
        half = view(file, SCENE.captured_at, inside, Window(150, 125, 25, 50))
        assert half.shares["oil"] == 0.5 and half.shares["water"] == 0.5
        assert view(file, SCENE.captured_at, inside, Window(150, 250, 25, 50)).shares["muddy_water"] == 1
        hidden = view(file, SCENE.captured_at, inside, Window(0, 200, 25, 50))
        assert hidden.seen_share == 0.5 and hidden.shares["water"] == 1 and "cloud" not in hidden.shares
        outside = view(file, datetime(2026, 7, 13, tzinfo=timezone.utc), inside, Window(-25, 0, 25, 50))
        assert outside.seen_share == 0 and not any(outside.shares.values())
        corner = view(file, SCENE.captured_at, inside, Window(-10, 0, 25, 50))
        assert corner.seen_share == pytest.approx(15 / 25)


def test_a_large_photo_is_looked_through_piece_by_piece(look, monkeypatch):
    asked = []
    whole = Photo.bands
    monkeypatch.setattr(Photo, "bands", lambda self, rows=slice(None), columns=slice(None): (
        asked.append((rows.stop - rows.start, columns.stop - columns.start)), whole(self, rows, columns))[1])
    monkeypatch.setattr(looking, "draw_photo", lambda *any_: b"")
    look(photo(oil=PLACE))
    assert len(asked) > 1 and max(max(size) for size in asked) <= 480


def test_a_photo_under_clouds_is_not_even_fetched(look, tmp_path, monkeypatch):
    monkeypatch.setattr(looking, "read_details", lambda scene: replace(DETAILS, cloud_percent=81))
    monkeypatch.setattr(looking, "read_photo", lambda *any_: pytest.fail("must not be fetched"))
    result = check_photo(SCENE.photo_id, NETWORK, tmp_path, look.file)
    assert (result.result, result.checkable_share, result.patches) == ("not_reliable", 0, [])
    with rasterio.open(look.file) as file:
        assert file.bounds == watched_tiles()["39TWE"] and not file.read(1).any()


def test_of_a_photo_only_the_part_with_watched_sea_is_fetched(look, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(looking, "read_details", lambda scene: DETAILS)
    monkeypatch.setattr(looking, "read_photo", lambda scene, details, bounds, folder: (asked.append((bounds, folder)), photo(oil=PLACE))[1])
    assert check_photo(SCENE.photo_id, NETWORK, tmp_path, look.file).result == "possible_slicks"
    assert asked == [(watched_tiles()["39TWE"], tmp_path)]
