"""POST /images: the owner of another satellite sends one radar image."""
import resource
import socket
import threading
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
import uvicorn
from fastapi.testclient import TestClient
from rasterio.enums import ColorInterp

import api.sending as sending
from src.images import files
from test_checks_storage import outcome, slick
from test_received import LEFT, SIDE, TOP, send

KEY, OTHER = "kazsar-key-0123456789-abc", "second-key-0123456789-abc"
WHEN = "2026-12-28T02:43:53Z"
CALL = {"captured_at": WHEN, "polarisation": "VV", "values": "db"}
NOW = datetime.now(timezone.utc)

@pytest.fixture
def door(client, tmp_path, monkeypatch):
    """The API with two satellites, a folder for the images and an empty folder for temporary files."""
    monkeypatch.setenv("SATELLITE_KEYS", f"kazsar-1:{KEY},second-2:{OTHER}")
    monkeypatch.setenv("IMAGE_DIR", str(tmp_path / "images"))
    monkeypatch.delenv("BUCKET", raising=False)
    (tmp_path / "temporary").mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "temporary"))
    return client

@pytest.fixture
def sea(tmp_path):
    """The bytes of an image of open sea."""
    send(tmp_path / "sent.tif")
    return (tmp_path / "sent.tif").read_bytes()

def post(door, body, key=KEY, headers=None, **call):
    told = {name: value for name, value in {**CALL, **call}.items() if value is not None}
    return door.post("/api/v1/images", params=told, content=body, headers={"X-API-Key": key, **(headers or {})})

def left_behind(tmp_path):
    return [path for path in (*(tmp_path / "images").rglob("*"), *(tmp_path / "temporary").rglob("*")) if path.is_file()]

def assert_refused(answer, status, words, db, tmp_path):
    """One sentence for the sender, and nothing is kept."""
    detail = answer.json()["detail"]
    assert answer.status_code == status and isinstance(detail, str) and words in detail, detail
    assert db.count_images() == {} and left_behind(tmp_path) == []

# ------------------------------------------------------------------ an image comes in
def test_an_image_is_stored_and_waits_for_its_check(door, db, sea, tmp_path):
    before = datetime.now(timezone.utc)
    answer = post(door, sea, noise_db="-22.5")
    assert answer.status_code == 201, answer.text
    image = answer.json()["image"]
    assert answer.json()["status"] == "success" and image == door.get(f"/api/v1/images/{image['image_id']}").json()["image"]
    assert answer.json()["sea_brightness_db"] == pytest.approx(-18, abs=0.1)
    assert image["image_id"].startswith("kazsar-1_20261228T024353_") and image["platform"] == "kazsar-1"
    assert (image["status"], image["check"]["state"], image["detector_tested"]) == ("stored", "waiting", False)
    assert image["valid_share"] == 1.0 and image["sea_area_km2"] == pytest.approx(625, rel=0.01)
    assert datetime.fromisoformat(image["captured_at"]) == datetime(2026, 12, 28, 2, 43, 53, tzinfo=timezone.utc)
    assert before <= datetime.fromisoformat(image["published_at"]) <= datetime.now(timezone.utc)
    row = db.image(image["image_id"])
    (kept,) = left_behind(tmp_path)
    assert kept == tmp_path / "images" / row["file_key"] and files.checksum(kept) == row["file_sha256"]
    assert row["file_key"] == f"radar/2026/12/{image['image_id']}-{row['file_sha256'][:12]}.tif"
    assert row["original_sha256"] == files.checksum(tmp_path / "sent.tif") and row["noise_db"] == -22.5

def test_the_same_image_again_is_the_same_image(door, db, sea):
    first, again = post(door, sea), post(door, sea, factor="1.0", band="1", polarisation="vv", captured_at="2026-12-28T06:43:53+04:00")
    assert (first.status_code, again.status_code) == (201, 200) and first.json() == again.json()
    corrected = post(door, sea, captured_at="2026-12-28T02:43:54Z")
    other = post(door, sea, OTHER)
    assert (corrected.status_code, other.status_code, other.json()["image"]["platform"]) == (201, 201, "second-2")
    assert db.count_images() == {"stored": 3}

def test_known_image_is_not_converted_again(door, sea, monkeypatch):
    post(door, sea)
    monkeypatch.setattr(sending, "place_on_grid", lambda *a, **b: pytest.fail("converted twice"))
    assert post(door, sea).status_code == 200

def test_a_file_without_an_announced_size(door, sea):
    assert post(door, (sea[start:start + 100_000] for start in range(0, len(sea), 100_000))).status_code == 201

def test_units_and_band_reach_the_conversion(door, db, tmp_path):
    told = send(tmp_path / "sent.tif", values="amplitude", factor=1.23e-6)
    body = (tmp_path / "sent.tif").read_bytes()
    assert_refused(post(door, body, values="amplitude"), 422, "calibrat", db, tmp_path)
    assert_refused(post(door, body, values="amplitude", factor=str(told["factor"]), band="2"), 422, "no band 2", db, tmp_path)
    assert post(door, body, values="amplitude", factor=str(told["factor"])).status_code == 201

# ------------------------------------------------------------------ what is refused
@pytest.mark.parametrize("call,words", [
    ({"captured_at": None}, "captured_at is missing"), ({"captured_at": "yesterday"}, "such as 2026-12-28T02:43:53Z"),
    ({"captured_at": "2026-12-28T06:43:53 04:00"}, "%2B"), ({"captured_at": "2026-12-28T02:43:53"}, "time zone"),
    ({"captured_at": "2026-12-28"}, "time zone"), ({"captured_at": "2021-03-31T23:59:59Z"}, "before 1 April 2021"),
    ({"captured_at": "0001-01-01T00:00:00+14:00"}, "before 1 April 2021"),
    ({"captured_at": (NOW + timedelta(minutes=8)).isoformat()}, "future"),
    ({"captured_at": "9999-12-31T23:59:59-14:00"}, "future"),
    ({"polarisation": None}, "polarisation is missing"), ({"polarisation": "RGB"}, "camera"),
    ({"polarisation": "VH"}, "VV or HH"), ({"values": None}, "values is missing"),
    ({"values": "dn"}, "db, power or amplitude"), ({"factor": "0", "values": "power"}, "factor must be a number above 0"),
    ({"factor": "-1", "values": "power"}, "above 0"), ({"factor": "nan", "values": "power"}, "above 0"),
    ({"factor": "inf", "values": "power"}, "above 0"), ({"factor": "1,2", "values": "power"}, "above 0"),
    ({"factor": "0.5"}, "leave factor out"), ({"band": "0"}, "band must be"), ({"band": "1.5"}, "band must be"),
    ({"band": "9" * 5000}, "band must be"), ({"noise_db": "22"}, "noise_db must be"), ({"noise_db": "nan"}, "noise_db must be"),
    ({"noise": "-22"}, "There is no parameter noise"), ({"polarization": "VV"}, "There is no parameter polarization")])
def test_wrong_calls(door, db, sea, tmp_path, call, words):
    assert_refused(post(door, sea, **call), 422, words, db, tmp_path)

def test_a_foreign_name_is_not_repeated_in_full(door, sea):
    assert len(post(door, sea, **{"x" * 3000: "1"}).json()["detail"]) < 300

@pytest.mark.parametrize("key", ["", "wrong", "test-admin-key"])
def test_wrong_key(door, db, sea, tmp_path, key):
    assert_refused(post(door, sea, key), 401, "Satellite key missing or wrong.", db, tmp_path)

def test_sending_is_closed_without_the_setting(door, db, sea, tmp_path, monkeypatch):
    monkeypatch.delenv("SATELLITE_KEYS")
    assert_refused(post(door, sea), 503, "not set up", db, tmp_path)

def photo(path):
    import rasterio
    from affine import Affine
    with rasterio.open(path, "w", driver="GTiff", width=600, height=600, count=3, dtype="uint8", crs="EPSG:32639",
                       transform=Affine(40, 0, LEFT, 0, -40, TOP), photometric="RGB") as file:
        file.write(np.full((3, 600, 600), 90, np.uint8))
        assert file.colorinterp[0] == ColorInterp.red

def far_away(path):
    from affine import Affine
    send(path, place=Affine(40, 0, 440_000, 0, -40, 3_000_000), change=lambda pixels: np.full_like(pixels, -18))

@pytest.mark.parametrize("write,words", [
    (photo, "colour photo"), (far_away, "watched sea"),
    (lambda path: path.write_text("<VRTDataset/>"), "not a GeoTIFF"), (lambda path: path.write_bytes(b""), "not a GeoTIFF"),
    (lambda path: (send(path), path.write_bytes(path.read_bytes()[:900_000])), "damaged")])
def test_wrong_files(door, db, tmp_path, write, words):
    write(tmp_path / "sent.tif")
    assert_refused(post(door, (tmp_path / "sent.tif").read_bytes()), 422, words, db, tmp_path)

def test_a_form_is_not_a_file(door, db, sea, tmp_path):
    answer = door.post("/api/v1/images", params=CALL, headers={"X-API-Key": KEY, "Content-Type": "multipart/form-data; boundary=x"},
                       content=b"--x\r\n\r\n" + sea + b"\r\n--x--")
    assert_refused(answer, 422, "not as a form", db, tmp_path)

@pytest.mark.parametrize("announced", [True, False])
def test_too_large(door, db, sea, tmp_path, monkeypatch, announced):
    monkeypatch.setattr(sending, "MOST_BYTES", len(sea) - 1)
    answer = post(door, sea if announced else iter([sea[:1000], sea[1000:]]))
    assert_refused(answer, 413, "larger than", db, tmp_path)

@pytest.mark.parametrize("folder", ["", "/proc/nowhere"])
def test_no_place_to_store(door, db, sea, tmp_path, monkeypatch, folder, caplog):
    monkeypatch.setenv("IMAGE_DIR", folder)
    assert_refused(post(door, sea), 503, "cannot store images", db, tmp_path)
    assert "IMAGE_DIR" in caplog.text or "folder cannot be used" in caplog.text

def test_the_bucket_goes_away_in_the_middle(door, db, sea, tmp_path, monkeypatch):
    def save(path, key):
        raise files.FileError("The storage bucket did not accept the request: SlowDown")
    monkeypatch.setattr(files, "save", save)
    assert_refused(post(door, sea), 503, "cannot store images", db, tmp_path)
    monkeypatch.undo()

# ------------------------------------------------------------------ one at a time
def test_one_at_a_time_while_the_others_get_answers(door, sea, monkeypatch):
    working, go_on, answers = threading.Event(), threading.Event(), []
    real = sending.place_on_grid
    def slow(*args, **more):
        working.set()
        assert go_on.wait(20)
        return real(*args, **more)
    monkeypatch.setattr(sending, "place_on_grid", slow)
    first = threading.Thread(target=lambda: answers.append(post(door, sea)))
    first.start()
    assert working.wait(20)
    second = post(door, sea, OTHER)
    assert (second.status_code, second.headers["Retry-After"]) == (503, "30") and "one image at a time" in second.json()["detail"]
    assert door.get("/api/v1/health").status_code == 200
    go_on.set()
    first.join()
    assert answers[0].status_code == 201 and post(door, sea, OTHER).status_code == 201

def test_a_failure_is_told_and_opens_the_door_again(door, db, sea, tmp_path, monkeypatch, caplog):
    with monkeypatch.context() as broken:
        broken.setattr(sending, "place_on_grid", lambda *a, **b: 1 / 0)
        assert_refused(post(door, sea), 500, "went wrong on this server", db, tmp_path)
        assert "ZeroDivisionError" in caplog.text
    assert post(door, sea).status_code == 201

def test_an_image_that_was_not_noted_can_be_sent_again(door, db, sea, monkeypatch):
    with monkeypatch.context() as broken:
        broken.setattr("src.storage.db.Database.add_received", lambda *a: 1 / 0)
        assert post(door, sea).status_code == 500 and db.count_images() == {}
    assert post(door, sea).status_code == 201 and db.count_images() == {"stored": 1}

@pytest.mark.parametrize("room", [1_000_000, 3_000])
def test_a_full_disk(door, db, sea, tmp_path, caplog, room):
    """A limit for the size of files stands in for the full disk: too small for the upload, or for our copy."""
    body = sea if room > 10_000 else tiny(tmp_path)
    usual = resource.getrlimit(resource.RLIMIT_FSIZE)
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (room, usual[1]))
        answer = post(door, body)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, usual)
    assert_refused(answer, 503, "cannot store images", db, tmp_path)
    assert "File too large" in caplog.text or "could not be written" in caplog.text
    assert post(door, body).status_code == 201

def tiny(tmp_path):
    """An image of a few hundred bytes that becomes larger on our grid."""
    from affine import Affine
    from rasterio.warp import transform
    (west, east), (south, north) = transform("EPSG:32639", "EPSG:4326", [LEFT, LEFT + SIDE], [TOP - SIDE, TOP])
    size = (int((east - west) / 0.0008), int((north - south) / 0.0008))
    change = lambda pixels: np.round(-18 + 3 * np.sin(np.arange(pixels.size) / 40).reshape(pixels.shape))
    send(tmp_path / "tiny.tif", Affine(0.0008, 0, west, 0, -0.0008, north), size, "EPSG:4326", change=change, dtype="int8",
         compress="deflate")
    return (tmp_path / "tiny.tif").read_bytes()

# ------------------------------------------------------------------ with a real server
@pytest.fixture
def server(door):
    """The same API behind a real port. Returns a function that opens a connection to it."""
    listening = socket.create_server(("127.0.0.1", 0))
    running = uvicorn.Server(uvicorn.Config(door.app, lifespan="off", log_level="warning"))
    thread = threading.Thread(target=running.run, kwargs={"sockets": [listening]})
    thread.start()
    yield lambda: socket.create_connection(listening.getsockname(), timeout=20)
    running.should_exit = True
    thread.join()

def head(key=KEY, size=900_000_000, query=f"captured_at={WHEN}&polarisation=VV&values=db"):
    return (f"POST /api/v1/images?{query} HTTP/1.1\r\nHost: x\r\nX-API-Key: {key}\r\nContent-Length: {size}\r\n"
            "Expect: 100-continue\r\n\r\n").encode()

@pytest.mark.parametrize("wrong,status", [({"key": "wrong"}, 401), ({"query": "values=db"}, 422), ({"size": 1_000_000_001}, 413)])
def test_refused_before_the_file_is_sent(server, wrong, status):
    with server() as connection:
        connection.sendall(head(**wrong))
        assert connection.recv(1000).startswith(f"HTTP/1.1 {status} ".encode())

def test_a_connection_that_breaks_leaves_nothing(server, door, db, sea, tmp_path):
    with server() as connection:
        connection.sendall(head())
        assert connection.recv(1000).startswith(b"HTTP/1.1 100 ")
        connection.sendall(sea)
    for _ in range(100):
        if post(door, b"").status_code == 422:     # the door is open again
            break
        time.sleep(0.05)
    assert db.count_images() == {} and left_behind(tmp_path) == []
    assert post(door, sea).status_code == 201

def test_a_connection_that_hangs_is_given_up(server, door, sea, monkeypatch):
    monkeypatch.setattr(sending, "UPLOAD_SECONDS", 0.3)
    with server() as connection:
        connection.sendall(head())
        assert connection.recv(1000).startswith(b"HTTP/1.1 100 ")
        connection.sendall(sea[:1000])
        assert connection.recv(1000).startswith(b"HTTP/1.1 408 ")
    assert post(door, sea).status_code == 201

# ------------------------------------------------------------------ what the others see
def test_satellites(door, db, sea, monkeypatch):
    from tests_support import store_image
    store_image(db, "A", NOW - timedelta(hours=3), NOW)
    db.check_done(db.claim_check(NOW), outcome(slick()), NOW)
    post(door, sea)
    nothing = {"waiting": 0, "oil": 0, "algae": 0, "muddy_water": 0, "not_oil": 0, "unsure": 0}
    body = door.get("/api/v1/satellites").json()
    last = [satellite.pop("last_image_at") for satellite in body["satellites"]]
    assert body == {"status": "success", "count": 3, "satellites": [
        {"platform": "kazsar-1", "detector_tested": False, "images": 1, "images_checked": 0, "finds": nothing},
        {"platform": "second-2", "detector_tested": False, "images": 0, "images_checked": 0, "finds": nothing},
        {"platform": "sentinel-1a", "detector_tested": True, "images": 1, "images_checked": 1, "finds": {**nothing, "waiting": 1}}]}
    assert (datetime.fromisoformat(last[0]), last[1]) == (datetime(2026, 12, 28, 2, 43, 53, tzinfo=timezone.utc), None)
    monkeypatch.setenv("SATELLITE_KEYS", "nonsense")
    assert [satellite["platform"] for satellite in door.get("/api/v1/satellites").json()["satellites"]] == ["kazsar-1", "sentinel-1a"]

def test_finds_say_whether_the_detector_was_tested(door, db, sea, monkeypatch):
    from tests_support import store_image
    monkeypatch.setenv("REVIEWER_KEYS", "anna:anna-key-0123456789-abc")
    store_image(db, "A", datetime(2026, 12, 28, 2, 43, 53, tzinfo=timezone.utc), NOW)
    post(door, sea)
    while image := db.claim_check(NOW):
        db.check_done(image, outcome(slick()), NOW)
    finds = {find["platform"]: find for find in door.get("/api/v1/candidates").json()["candidates"]}
    assert {name: find["detector_tested"] for name, find in finds.items()} == {"kazsar-1": False, "sentinel-1a": True}
    theirs = finds["kazsar-1"]
    single = door.get(f"/api/v1/candidates/{theirs['patch_id']}").json()
    assert single["candidate"].items() >= theirs.items() and single["nearby"] == []
    answered = door.post(f"/api/v1/candidates/{theirs['patch_id']}/review", json={"answer": "oil"},
                         headers={"X-API-Key": "anna-key-0123456789-abc"}).json()
    assert answered["candidate"]["detector_tested"] is False and answered["incident"]["image_id"] == theirs["image_id"]

def test_health_says_what_is_on(door, db, monkeypatch):
    health = door.get("/api/v1/health").json()
    assert (health["images"]["sentinel_1"], health["sending"]) == ("on", {"status": "ready"})
    db.worker_alive(NOW, sentinel_1=False)
    monkeypatch.delenv("SATELLITE_KEYS")
    health = door.get("/api/v1/health").json()
    assert (health["images"]["sentinel_1"], health["sending"]) == ("off", {"status": "not_set_up"})

def test_a_wrong_setting_is_in_the_log_at_the_start(door, caplog, monkeypatch):
    for setting, told in (("nonsense-0123456789-abcdef", True), ("", False)):
        caplog.clear()
        monkeypatch.setenv("SATELLITE_KEYS", setting)
        monkeypatch.setattr("api.app._db", None)
        with TestClient(door.app):
            assert ("SATELLITE_KEYS" in caplog.text) is told and "nonsense" not in caplog.text

def test_docs_can_send_a_file(door):
    call = door.get("/openapi.json").json()["paths"]["/api/v1/images"]["post"]
    assert call["requestBody"]["content"] == {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}
    assert {one["name"]: one["required"] for one in call["parameters"]} == {
        "captured_at": True, "polarisation": True, "values": True, "factor": False, "band": False, "noise_db": False}
    assert call["security"] == [{"Satellite key": []}] and {"200", "201", "401", "413", "422", "503"} <= set(call["responses"])
