import io
import json
import logging
import shutil
import subprocess
import tarfile
from datetime import datetime, timezone

import numpy as np
import pytest
import rasterio
import requests
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds

from src.area.area import CRS, sea_mask, sea_part
from src.images import radar
from src.images.radar import PROCESS_URL, TOKEN_URL, LoginError, RadarError, ServiceError, fetch_image, to_db

NAME = "S1D_IW_GRDH_1SDV_20261224T142152_20261224T142225_006048_00BB48_6FD5_COG"
ACQUISITION = NAME[:62]
SECRET, TOKEN = "s3cret-word", "t0ken-word"

def box(west, south, east, north):
    return {"type": "Polygon", "coordinates": [[[west, south], [east, south], [east, north],
                                                [west, north], [west, south]]]}

def image(footprint):
    return {"image_id": NAME, "footprint": footprint,
            "captured_at": datetime(2026, 12, 24, 14, 21, 52, 400000, tzinfo=timezone.utc),
            "capture_ended_at": datetime(2026, 12, 24, 14, 22, 25, 100000, tzinfo=timezone.utc)}

OPEN_SEA = image(box(50.2, 42.0, 51.6, 43.1))   # about 115 x 122 km, so more than one piece
AKTAU = image(box(50.9, 43.45, 51.4, 43.75))    # half sea, half town

def pattern(bounds, shape):
    """A number for each pixel that depends only on where it is in the world."""
    left, _, _, top = bounds
    columns = left / 40 + np.arange(shape[1])
    rows = top / 40 - np.arange(shape[0])
    return (1 + (columns[None, :] * 7 + rows[:, None] * 1301) % 60000).astype("uint16")

class Answer:
    def __init__(self, status=200, content=b"", headers=None):
        self.status_code, self.content, self.headers = status, content, headers or {}
    def json(self):
        try:
            return json.loads(self.content)
        except ValueError:
            raise requests.JSONDecodeError("not JSON", "", 0)

class Service:
    """Stands in for the Copernicus login and image service."""
    def __init__(self, pixels=pattern, products=(ACQUISITION + "_0A1B",), problems=()):
        self.pixels, self.products, self.problems = pixels, list(products), list(problems)
        self.logins, self.requests, self.tokens = [], [], []

    def post(self, url, timeout, auth=None, data=None, json=None, headers=None):
        if url == TOKEN_URL:
            self.logins.append((auth, data))
            return Answer(content=b'{"access_token": "%s", "expires_in": 600}' % TOKEN.encode())
        assert url == PROCESS_URL
        self.requests.append(json)
        self.tokens.append(headers["Authorization"])
        assert headers["Accept"] == "application/tar"
        if self.problems:
            problem = self.problems.pop(0)
            if isinstance(problem, BaseException):
                raise problem
            if problem is not None:
                return problem
        return self.piece(json)

    def piece(self, request):
        bounds, output = request["input"]["bounds"]["bbox"], request["output"]
        shape = output["height"], output["width"]
        vv = np.broadcast_to(self.pixels(bounds, shape), shape).astype("uint16")
        with MemoryFile() as memory:
            with memory.open(driver="GTiff", width=shape[1], height=shape[0], count=2, dtype="uint16", crs=CRS,
                             transform=from_bounds(*bounds, shape[1], shape[0])) as out:
                out.write(np.stack([vv, np.where(vv > 0, vv + 1, 0).astype("uint16")]))
            tiff = memory.read()
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w") as tar:
            for name, content in (("default.tif", tiff), ("userdata.json", dumps({"products": self.products}))):
                info = tarfile.TarInfo(name)
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
        return Answer(content=packed.getvalue(), headers={"x-processingunits-spent": "1.5"})

def dumps(value):
    return json.dumps(value).encode()

@pytest.fixture(autouse=True)
def login(monkeypatch):
    monkeypatch.setenv("CDSE_CLIENT_ID", "client-id")
    monkeypatch.setenv("CDSE_CLIENT_SECRET", SECRET)

@pytest.fixture(autouse=True)
def waits(monkeypatch):
    seconds = []
    monkeypatch.setattr(radar.time, "sleep", seconds.append)
    return seconds

@pytest.fixture
def target(tmp_path):
    return tmp_path / "image.tif"

def test_pieces_are_joined_without_gaps_or_doubled_rows(target):
    service = Service()
    result = fetch_image(OPEN_SEA, target, service)
    with rasterio.open(target) as file:
        assert (file.crs.to_string(), file.res, file.count, file.dtypes[0], file.nodata) == (
            "EPSG:32639", (40, 40), 2, "uint16", 0)
        assert tuple(file.bounds) == sea_part(OPEN_SEA["footprint"]).bounds
        assert file.width > 2500 and file.height > 2500
        expected = np.where(sea_mask(tuple(file.bounds)), pattern(file.bounds, file.shape), 0)
        assert (file.read(1) == expected).all()
        assert (file.read(2)[expected > 0] == expected[expected > 0] + 1).all()
        assert file.tags()["IMAGE_ID"] == NAME
    assert len(service.requests) == 4
    assert max(max(r["output"]["width"], r["output"]["height"]) for r in service.requests) <= 2500
    assert result.units_spent == 6.0 and result.valid_share == 1.0

def test_what_is_asked_for(target):
    service = Service()
    fetch_image(AKTAU, target, service)
    data = service.requests[0]["input"]["data"][0]
    assert data["type"] == "sentinel-1-grd"
    assert data["dataFilter"] == {
        "timeRange": {"from": "2026-12-24T14:21:51Z", "to": "2026-12-24T14:22:24Z"},
        "acquisitionMode": "IW", "polarization": "DV", "resolution": "HIGH"}
    assert data["processing"]["backCoeff"] == "SIGMA0_ELLIPSOID" and data["processing"]["orthorectify"] is True
    assert service.requests[0]["input"]["bounds"]["properties"]["crs"].endswith("/32639")
    assert service.logins == [(("client-id", SECRET), {"grant_type": "client_credentials"})]
    assert service.tokens == [f"Bearer {TOKEN}"]

def test_known_brightness_survives(target):
    fetch_image(AKTAU, target, Service(pixels=lambda bounds, shape: round((-20 + 60) * 500)))
    with rasterio.open(target) as file:
        stored = file.read(1)
    assert np.abs(to_db(stored[stored > 0]) + 20).max() < 0.01
    assert np.isnan(to_db(np.array([0], dtype="uint16")))[0]

@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_script_that_runs_at_copernicus():
    cases = [[], [{"VV": 0.01, "VH": 0.001, "dataMask": 1}], [{"VV": 0.01, "VH": 0.0, "dataMask": 1}],
             [{"VV": 0.5, "VH": 0.5, "dataMask": 0}], [{"VV": 1e9, "VH": 1e-9, "dataMask": 1}]]
    scenes = {"orbits": [{"tiles": [{"sentinel1ProductId": "A"}, {"sentinel1ProductId": "B"}]}]}
    program = (radar.EVALSCRIPT + f"\nconst out = {{}}; updateOutputMetadata({json.dumps(scenes)}, {{}}, out);"
               f"\nconsole.log(JSON.stringify([{json.dumps(cases)}.map(c => evaluatePixel(c)), out.userData, setup()]))")
    pixels, userdata, setup = json.loads(subprocess.run(
        ["node", "-e", program], capture_output=True, text=True, check=True).stdout)
    assert pixels[0] == [0, 0]
    assert pixels[1] == [20000, 15000]           # -20 dB and -30 dB
    assert pixels[2] == [20000, 1]               # very dark sea, as under oil, is not "no data"
    assert pixels[3] == [0, 0]                   # outside the image
    assert pixels[4] == [65535, 1]               # never wraps around
    assert userdata == {"products": ["A", "B"]}
    assert setup["mosaicking"] == "ORBIT" and setup["output"]["sampleType"] == "UINT16"

def test_land_and_coast_are_empty(target):
    result = fetch_image(AKTAU, target, Service())
    with rasterio.open(target) as file:
        mask, stored = sea_mask(tuple(file.bounds)), file.read()
        (x,), (y,) = rasterio.warp.transform("EPSG:4326", CRS, [51.21], [43.60])
        assert stored[:, file.index(x, y)[0], file.index(x, y)[1]].tolist() == [0, 0]  # Aktau port
    assert 0.2 < mask.mean() < 0.9
    assert (stored[:, ~mask] == 0).all() and (stored[:, mask] > 0).all()
    assert result.valid_share == 1.0

@pytest.mark.parametrize("products", [["S1D_IW_GRDH_1SDV_20261224T142127_20261224T142152_006048_00BB48_C050"],
                                      [ACQUISITION + "_0A1B", "S1C_IW_GRDH_1SDV_20261224T142127_20261224T142152_006048_00BB48_C050"],
                                      [], [None]])
def test_wrong_source_is_refused(target, products):
    with pytest.raises(RadarError, match="another image") as failure:
        fetch_image(OPEN_SEA, target, Service(products=products))
    assert not target.exists()
    assert failure.value.units_spent == 1.5

def test_empty_piece_without_a_source_is_fine(target):
    class Edge(Service):  # the image does not reach the first piece
        def piece(self, request):
            first = len(self.requests) == 1
            self.products = [] if first else [NAME + ".SAFE"]
            self.pixels = (lambda bounds, shape: 0) if first else pattern
            return super().piece(request)
    assert 0.3 < fetch_image(OPEN_SEA, target, Edge()).valid_share < 0.9

def test_no_pixels_is_an_error(target):
    with pytest.raises(RadarError, match="^No radar data returned.$") as failure:
        fetch_image(AKTAU, target, Service(pixels=lambda bounds, shape: 0, products=[]))
    assert not target.exists() and failure.value.units_spent == 1.5

def test_expired_token_is_renewed_once(target):
    service = Service(problems=[Answer(401)])
    fetch_image(AKTAU, target, service)
    assert len(service.logins) == 2 and len(service.requests) == 2
    with pytest.raises(RadarError, match="401"):
        fetch_image(AKTAU, target, Service(problems=[Answer(401)] * 9))

def test_busy_service_is_given_time(target, waits):
    fetch_image(AKTAU, target, Service(problems=[Answer(429, headers={"Retry-After": "2500"})]))
    assert waits == [2.5]                        # Copernicus gives milliseconds
    with pytest.raises(RadarError, match="429"):  # an hour is too long to block other work
        fetch_image(AKTAU, target, Service(problems=[Answer(429, headers={"Retry-After": "3600000"})]))
    assert waits == [2.5]

def test_short_outage_is_survived(target, waits):
    service = Service(problems=[Answer(502), requests.ConnectionError("reset")])
    assert fetch_image(AKTAU, target, service).valid_share == 1.0
    assert len(waits) == 2
    with pytest.raises(RadarError, match="502"):
        fetch_image(AKTAU, target, Service(problems=[Answer(502)] * 9))

def test_damaged_answer_is_an_error(target):
    with pytest.raises(RadarError, match="could not be read"):
        fetch_image(AKTAU, target, Service(problems=[Answer(200, b"not a tar file")]))
    assert not target.exists()

def test_reason_from_copernicus_is_kept_but_never_a_secret(target, caplog):
    caplog.set_level(logging.DEBUG)
    body = dumps({"error": {"message": f"Bad thing with {TOKEN} and {SECRET}", "code": "COMMON_BAD_PAYLOAD"}})
    with pytest.raises(RadarError) as failure:
        fetch_image(AKTAU, target, Service(problems=[Answer(400, body)]))
    assert "HTTP 400" in str(failure.value) and "Bad thing" in str(failure.value)
    shown = str(failure.value) + repr(failure.value.__cause__) + caplog.text
    assert TOKEN not in shown and SECRET not in shown

def test_wrong_login_and_missing_login_are_clear(target, monkeypatch):
    class Refused(Service):
        def post(self, url, **options):
            return Answer(401, b'{"error": "invalid_client"}')
    with pytest.raises(LoginError, match="refused CDSE_CLIENT_ID and CDSE_CLIENT_SECRET"):
        fetch_image(AKTAU, target, Refused())
    monkeypatch.setenv("CDSE_CLIENT_SECRET", " ")
    with pytest.raises(LoginError, match="CDSE_CLIENT_ID and CDSE_CLIENT_SECRET are not set"):
        fetch_image(AKTAU, target, Service())

@pytest.mark.parametrize("problem", [Answer(401), Answer(403), Answer(429), Answer(503), requests.ConnectionError("x")])
def test_trouble_with_the_service_is_not_the_images_fault(target, problem):
    with pytest.raises(ServiceError):
        fetch_image(AKTAU, target, Service(problems=[problem] * 9))

@pytest.mark.parametrize("problem", [Answer(400), Answer(200, b"not a tar file")])
def test_trouble_with_one_image_is_told_apart(target, problem):
    with pytest.raises(RadarError) as failure:
        fetch_image(AKTAU, target, Service(problems=[problem] * 9))
    assert not isinstance(failure.value, ServiceError)

def test_login_service_that_is_down_is_a_service_problem(target):
    class Down(Service):
        def post(self, url, **options):
            return Answer(503)
    with pytest.raises(ServiceError) as failure:
        fetch_image(AKTAU, target, Down())
    assert not isinstance(failure.value, LoginError)

def test_unusual_waiting_time_is_not_a_crash(target, waits):
    date = Answer(429, headers={"Retry-After": "Mon, 28 Dec 2026 12:00:00 GMT"})
    assert fetch_image(AKTAU, target, Service(problems=[date])).valid_share == 1.0
    assert waits == [5.0]

def test_units_are_known_when_the_download_is_stopped(target):
    class Stop(BaseException):
        pass
    with pytest.raises(Stop) as stop:
        fetch_image(OPEN_SEA, target, Service(problems=[None, None, Stop()]))
    assert stop.value.units_spent == 3.0 and not target.exists()

def test_missing_unit_count_is_estimated(target, caplog):
    class Silent(Service):
        def piece(self, request):
            answer = super().piece(request)
            answer.headers = {}
            return answer
    service = Silent()
    spent = fetch_image(AKTAU, target, service).units_spent
    output = service.requests[0]["output"]
    # Measured on 28 December 2026: 0.32 units for 250 x 250 pixels.
    assert spent == pytest.approx(output["width"] * output["height"] / 250 ** 2 * 0.32, rel=0.02)
    assert "x-processingunits-spent" in caplog.text
