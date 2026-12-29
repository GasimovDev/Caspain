import math
from datetime import datetime, timezone

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from src.images import sentinel2
from src.images.sentinel2 import (BANDS, PhotoError, details_from, find_photos, read_details, read_photo, scene_from,
                                  without_air)

NAME = "S2B_MSIL1C_20260713T072619_N0512_R049_T39TVE_20260713T092239"
AGAIN = "S2B_MSIL1C_20260713T072619_N0512_R049_T39TVE_20260715T010101"
OLD = "S2A_MSIL1C_20210801T072621_N0301_R049_T39TVE_20210801T092239"
UTC = timezone.utc
FOLDER = f"tiles/39/T/VE/{NAME}.SAFE/"
GRANULE = FOLDER + "GRANULE/L1C_T39TVE_A048838_20260713T073211/"
TEXT = """<n1:Level-1C_Tile_ID><n1:Geometric_Info><Tile_Geocoding><HORIZONTAL_CS_CODE>EPSG:32639</HORIZONTAL_CS_CODE>
<Geoposition resolution="10"><ULX>399960</ULX><ULY>4500000</ULY></Geoposition></Tile_Geocoding><Tile_Angles>
<Mean_Sun_Angle><ZENITH_ANGLE unit="deg">23.0</ZENITH_ANGLE><AZIMUTH_ANGLE unit="deg">138.0</AZIMUTH_ANGLE></Mean_Sun_Angle>
<Mean_Viewing_Incidence_Angle_List>
<Mean_Viewing_Incidence_Angle bandId="0"><ZENITH_ANGLE unit="deg">3.0</ZENITH_ANGLE><AZIMUTH_ANGLE unit="deg">359</AZIMUTH_ANGLE></Mean_Viewing_Incidence_Angle>
<Mean_Viewing_Incidence_Angle bandId="1"><ZENITH_ANGLE unit="deg">5.0</ZENITH_ANGLE><AZIMUTH_ANGLE unit="deg">1</AZIMUTH_ANGLE></Mean_Viewing_Incidence_Angle>
</Mean_Viewing_Incidence_Angle_List></Tile_Angles></n1:Geometric_Info>
<CLOUDY_PIXEL_PERCENTAGE>0.2049</CLOUDY_PIXEL_PERCENTAGE></n1:Level-1C_Tile_ID>"""


class Answer:
    def __init__(self, status=200, body=None, content=b""):
        self.status_code, self._body, self.content, self.text = status, body, content, content.decode("latin-1")

    def json(self):
        return self._body

    def iter_content(self, size):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *problem):
        return False


class Archive:
    """Stands in for Google's archive: folder lists in pages of two, and files."""

    def __init__(self, files):
        self.files, self.failures = files, 0

    def get(self, url, params=None, **options):
        if self.failures:
            self.failures -= 1
            return Answer(503)
        if url != sentinel2.LIST_URL:
            name = url.removeprefix(sentinel2.FILE_URL)
            return Answer(content=self.files[name]) if name in self.files else Answer(404)
        below = sorted({params["prefix"] + rest.split("/")[0] + ("/" if "/" in rest else "")
                        for rest in (name[len(params["prefix"]):] for name in self.files if name.startswith(params["prefix"]))})
        first = int(params.get("pageToken", 0))
        page = below[first:first + 2]
        return Answer(body={"prefixes": [n for n in page if n.endswith("/")],
                            "items": [{"name": n} for n in page if not n.endswith("/")],
                            **({"nextPageToken": str(first + 2)} if first + 2 < len(below) else {})})


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(sentinel2.time, "sleep", lambda seconds: None)


def picture(tmp_path, values, metres):
    """The bytes of a JPEG 2000 file on the grid of the tile."""
    path = tmp_path / "one.jp2"
    values = np.atleast_3d(values.T).T
    with rasterio.open(path, "w", driver="JP2OpenJPEG", width=values.shape[2], height=values.shape[1], count=values.shape[0],
                       dtype=values.dtype, crs="EPSG:32639", transform=from_origin(399960, 4500000, metres, metres),
                       QUALITY="100", REVERSIBLE="YES") as file:
        file.write(values)
    data = path.read_bytes()
    path.unlink()
    return data


@pytest.fixture
def archive(tmp_path):
    files = {GRANULE + "MTD_TL.xml": TEXT.encode(), FOLDER + "manifest.safe": b""}
    for number, band in enumerate(BANDS):
        metres = 60 if band == "B01" else 10 if band in ("B02", "B03", "B04", "B08") else 20
        values = np.full((2400 // metres,) * 2, 2000 + 10 * number, "uint16")
        values[:, :600 // metres] = 0                                       # outside the track
        files[GRANULE + f"IMG_DATA/T39TVE_20260713T072619_{band}.jp2"] = picture(tmp_path, values, metres)
    cloud = np.zeros((3, 40, 40), "uint8")
    cloud[1, 30:, 30:] = 1
    files[GRANULE + "QI_DATA/MSK_CLASSI_B00.jp2"] = picture(tmp_path, cloud, 60)
    return Archive(files)


def test_the_name_says_what_when_and_how_the_numbers_are_stored():
    scene = scene_from(f"tiles/39/T/VE/{NAME}.SAFE/")
    assert (scene.platform, scene.tile, scene.orbit, scene.offset) == ("sentinel-2b", "39TVE", 49, -1000)
    assert scene.captured_at == datetime(2026, 7, 13, 7, 26, 19, tzinfo=UTC)
    assert scene.folder == FOLDER
    assert scene_from(OLD).offset == 0
    assert scene_from(f"tiles/39/T/VE/{NAME}.SAFE_$folder$").photo_id == NAME
    assert scene_from("tiles/39/T/VE/readme.txt") is None


def test_a_scene_that_was_processed_twice_counts_once():
    names = [f"tiles/39/T/VE/{name}.SAFE/x" for name in (NAME, AGAIN, OLD)]
    found = find_photos("39TVE", datetime(2026, 7, 1, tzinfo=UTC), datetime(2026, 8, 1, tzinfo=UTC),
                        Archive(dict.fromkeys(names, b"")))
    assert [scene.photo_id for scene in found] == [AGAIN]


def test_a_busy_archive_is_asked_again_and_a_missing_file_is_not(archive):
    archive.failures = 2
    assert read_details(scene_from(NAME), archive).cloud_percent == pytest.approx(0.2049)
    archive.failures = 99
    with pytest.raises(PhotoError, match="status 503"):
        read_details(scene_from(NAME), archive)


def test_the_angles_are_averaged_around_the_north():
    details = details_from(TEXT, GRANULE)
    assert (details.left, details.top, details.crs) == (399960, 4500000, "EPSG:32639")
    assert details.view_zenith == 4 and min(details.view_azimuth, 360 - details.view_azimuth) < 0.01


@pytest.mark.parametrize("sun, view, turned, glare", [(30, 30, 180, 0), (30, 0, 77, 30), (30, 10, 0, 40)])
def test_glare_is_the_distance_to_the_mirrored_sun(sun, view, turned, glare):
    text = TEXT.replace(">23.0<", f">{sun}<").replace(">138.0<", f">{turned}<")
    text = text.replace(">3.0<", f">{view}<").replace(">5.0<", f">{view}<").replace(">359<", ">0<").replace(">1<", ">0<")
    assert details_from(text, "").glare_angle == pytest.approx(glare, abs=0.1)


def test_a_description_without_angles_is_refused():
    with pytest.raises(PhotoError, match="not complete"):
        details_from(TEXT.replace("Mean_Viewing_Incidence_Angle ", "Other "), "")


def test_a_black_sea_is_black_again_without_the_air():
    """What a satellite sees over a black sea: published Rayleigh reflectance for sun 40 and view 0 degrees is
    about 0.09 at 443 nm and 0.017 at 665 nm (US standard atmosphere, single scattering is a few percent lower)."""
    details = details_from(TEXT.replace(">23.0<", ">40.0<").replace(">3.0<", ">0.0<").replace(">5.0<", ">0.0<"), "")
    assert without_air(np.array(0.0), 0, details) == pytest.approx(-0.09 / math.exp(-0.236 / 2 * 2.31), rel=0.35)
    assert abs(without_air(np.array(0.0), 9, details)) < 0.001
    bright = without_air(np.array(0.25), 3, details)
    assert 0.2 < bright < 0.3


@pytest.mark.parametrize("fetched_first", [True, False])
def test_reading_puts_every_band_on_one_grid(archive, tmp_path, monkeypatch, fetched_first):
    if not fetched_first:                                                   # read "over the network" from a folder
        for name, data in archive.files.items():
            (tmp_path / "web" / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / "web" / name).write_bytes(data)
        real = rasterio.open
        monkeypatch.setattr(sentinel2.rasterio, "open", lambda path, **options: real(
            path.replace("/vsicurl/" + sentinel2.FILE_URL, f"{tmp_path}/web/"), **options))
    details = read_details(scene_from(NAME), archive)
    bounds = (399960 - 200, 4500000 - 2400, 399960 + 2400, 4500000 + 400)   # beyond the tile in the west and north
    photo = read_photo(scene_from(NAME), details, bounds, tmp_path if fetched_first else None, 20, archive)
    assert photo.bands.shape == (11, 140, 130) and photo.bands.dtype == np.float32
    assert np.isnan(photo.bands[:, :19]).all() and np.isnan(photo.bands[:, :, :39]).all()
    inside = photo.bands[:, 25:, 45:]
    assert np.isfinite(inside).all()
    for band in range(11):
        expected = without_air(np.array((2000 + 10 * band - 1000) / 10000), band, details)
        assert inside[band].mean() == pytest.approx(float(expected), abs=0.002)
    assert photo.clear[50, 60]
    assert not photo.clear[:19].any() and not photo.clear[:, :39].any()     # not seen
    cloud_row, cloud_column = 20 + 1800 // 20, 10 + 1800 // 20
    assert not photo.clear[cloud_row:, cloud_column:].any()
    assert not photo.clear[cloud_row - 8, cloud_column + 5]                 # 160 m beside the cloud
    assert photo.clear[cloud_row - 14, cloud_column + 5]


def test_a_photo_with_a_missing_band_is_refused(archive):
    del archive.files[GRANULE + "IMG_DATA/T39TVE_20260713T072619_B11.jp2"]
    details = read_details(scene_from(NAME), archive)
    with pytest.raises(PhotoError, match="not complete"):
        read_photo(scene_from(NAME), details, (399960, 4497600, 402360, 4500000), None, 20, archive)
