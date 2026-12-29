"""Which photo and map say something about a find, and how its type is named again when they arrive."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest
import rasterio
from psycopg.types.json import Jsonb
from rasterio.transform import from_origin
from rasterio.warp import transform_geom

from src.area.area import CRS, GRID_M
from src.detection import evidence
from src.detection.check import CheckResult, PossibleSlick
from src.detection.evidence import name_finds
from src.detection.kind import NETWORK_AGREES, NETWORK_DOUBTS, MapView
from src.images import files
from src.images.catalogue import CatalogueImage
from tests.tests_support import PNG, store_image

UTC = timezone.utc
NOON = datetime(2026, 7, 13, 12, tzinfo=UTC)
LEFT, TOP = 460_000, 4_500_000
KINDS = "water,oil,algae,mud,floating,solid,cloud"


def box(left, bottom, right, top):
    ring = [(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]
    return transform_geom(CRS, "EPSG:4326", {"type": "Polygon", "coordinates": [ring]}, precision=6)


PLACE = box(LEFT + 4000, TOP - 8000, LEFT + 8000, TOP - 4000)       # 4 by 4 km


def find(outline=PLACE, **other):
    return PossibleSlick(outline=outline, centre_lat=40.6, centre_lon=50.6, area_km2=16.0, length_km=5.6, contrast_db=7.0,
                         wind_ms=5.0, score=70, picture=PNG, likely_type="oil", type_confidence="low", type_reasons=["Radar"], **other)


@pytest.fixture
def world(db, tmp_path, monkeypatch):
    """A radar find at 02:43 on 13 July, and ways to add photos and maps."""
    monkeypatch.setenv("IMAGE_DIR", str(tmp_path / "files"))
    for name in ("BUCKET", "ENDPOINT", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY"):
        monkeypatch.delenv(name, raising=False)

    def result(patches):
        return CheckResult("possible_slicks" if patches else "nothing_found", 0.9, {}, None, None, None, "test-1", patches)

    def radar(name="R1", moment=NOON.replace(hour=2, minute=43), patches=(find(),)):
        store_image(db, name, moment, NOON)
        db.check_done(db.claim_check(NOON), result(list(patches)), NOON)

    def photo(name, moment, kind, share=1.0, left=LEFT, changed=False):
        """A photo of 20 by 20 km that shows this kind (0 is clouds) on a share of its rows, and clean water on the rest."""
        side = 20_000 // GRID_M
        kinds = np.full((side, side), 1, np.uint8)
        kinds[:round((4000 + 4000 * share) / GRID_M)] = kind
        path = tmp_path / f"{name}.tif"
        with rasterio.open(path, "w", driver="GTiff", width=side, height=side, count=1, dtype="uint8", crs=CRS,
                           transform=from_origin(left, TOP, GRID_M, GRID_M), nodata=0) as file:
            file.update_tags(KINDS=KINDS)
            file.write(kinds, 1)
        stored(name, "photo", moment, path, box(left, TOP - 20_000, left + 20_000, TOP))

    def stored(name, source, moment, path, footprint):
        db.add_images([CatalogueImage(image_id=name, platform="sentinel-2b", captured_at=moment, capture_ended_at=moment,
                                      published_at=moment, orbit_direction="descending", relative_orbit=49, footprint=footprint,
                                      sea_area_km2=400.0)], source)
        image = db.claim_image(NOON, source=source)
        db.image_read(image, files.save(path, f"{source}/{name}.tif"), 0.0, result([]), NOON)

    def type_of(number=0):
        row = db.finds_around(NOON, timedelta(days=30))[number]
        return row["likely_type"], row["type_confidence"], row["type_reasons"]

    return SimpleNamespace(radar=radar, photo=photo, stored=stored, type=type_of, db=db, folder=tmp_path)


def test_a_photo_of_the_same_day_names_the_type(world):
    world.radar()
    world.photo("P1", NOON.replace(hour=7), 2)
    name_finds(world.db, NOON)
    kind, confidence, reasons = world.type()
    assert (kind, confidence) == ("oil", "high")
    assert reasons[1] == "The colour photo of 13 July, 07:00 UTC shows oil on 100% of this place."


def test_the_radar_find_that_comes_after_the_photo_is_named_too(world):
    world.photo("P1", NOON.replace(hour=7), 3)
    world.radar()
    name_finds(world.db, NOON.replace(hour=2, minute=43))
    assert world.type()[:2] == ("algae", "medium")


@pytest.mark.parametrize("change", [
    dict(moment=NOON - timedelta(hours=36)),            # more than a day apart
    dict(left=LEFT + 40_000),                           # another place
    dict(kind=0),                                       # clouds
])
def test_photos_that_say_nothing_about_the_find(world, change):
    world.radar()
    world.photo("P1", **{"moment": NOON.replace(hour=7), "kind": 3, **change})
    name_finds(world.db, NOON)
    assert world.type() == ("oil", "low", ["Radar shows a dark, smooth place. Oil does that, but calm water and algae can too."])


def test_the_closest_photo_that_saw_the_place_counts(world):
    world.radar()
    world.photo("CLOUDS", NOON.replace(hour=5), 0)
    world.photo("ALGAE", NOON.replace(hour=7), 3)
    world.photo("MUD", NOON.replace(hour=9), 4)
    name_finds(world.db, NOON)
    assert world.type()[0] == "algae"


def test_a_find_that_a_person_answered_keeps_its_type(world):
    world.radar()
    number = world.db.finds_around(NOON, timedelta(days=1))[0]["patch_id"]
    world.db.add_review(number, "test-1", "unsure", None, None, NOON)
    world.photo("P1", NOON.replace(hour=7), 3)
    name_finds(world.db, NOON)
    assert world.type()[0] == "oil"


def test_only_finds_of_about_that_time_are_named(world):
    world.radar()
    world.photo("P1", NOON.replace(hour=7), 3)
    name_finds(world.db, NOON + timedelta(days=5))
    assert world.type()[0] == "oil"


def test_a_map_is_asked_for_its_values(world, monkeypatch):
    world.radar()
    path = world.folder / "map.tif"
    with rasterio.open(path, "w", driver="GTiff", width=40, height=40, count=1, dtype="uint8", crs=CRS,
                       transform=from_origin(LEFT, TOP, 500, 500)) as file:
        file.write(np.ones((40, 40), np.uint8), 1)
    world.stored("S3-2026-07-13", "map", NOON.replace(hour=7), path, box(LEFT, TOP - 20_000, LEFT + 20_000, TOP))
    asked = []

    def view(file, captured_at, inside, window):
        asked.append((captured_at, int(inside.sum())))
        return MapView(captured_at, 0.9, {"algae": 0.8, "muddy_water": 0}, 30.0, 8.0, 1.0, 1.0, 26.0)
    monkeypatch.setitem(evidence.VIEWS, "map", view)
    name_finds(world.db, NOON)
    assert asked == [(NOON.replace(hour=7), 64)]        # 8 by 8 pixels of 500 m
    assert world.type()[:2] == ("algae", "medium")


@pytest.mark.parametrize("damage", ["gone", "changed"])
def test_a_file_that_is_damaged_stops_nothing(world, damage, caplog):
    world.radar()
    world.photo("P1", NOON.replace(hour=7), 3)
    (file,) = (world.folder / "files").rglob("P1*")
    file.unlink() if damage == "gone" else file.write_bytes(b"something else")
    name_finds(world.db, NOON)
    assert world.type()[:2] == ("oil", "low") and "P1" in caplog.text


@pytest.mark.parametrize("opinion", [True, False, None])
def test_the_opinion_of_the_radar_network_is_not_forgotten(db, world, opinion):
    """Expected: naming the type again, because a cloudy photo came in, keeps what the radar network said."""
    world.radar(patches=[find(network_agrees=opinion)])
    assert name_finds(db, NOON) == 1
    (row,) = db.finds_around(NOON, timedelta(days=30))
    assert (row["likely_type"], row["type_confidence"]) == ("oil", "low")
    assert (NETWORK_AGREES in row["type_reasons"], NETWORK_DOUBTS in row["type_reasons"]) == (opinion is True, opinion is False)
