import hashlib

import boto3
import pytest
import requests
from moto.server import ThreadedMotoServer

from src.images import files

@pytest.fixture(params=["folder", "bucket"])
def storage(request, tmp_path, monkeypatch):
    for name in ("BUCKET", "ENDPOINT", "REGION", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("IMAGE_DIR", str(tmp_path / "images"))
    if request.param == "folder":
        yield request.param
        return
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    requests.post(f"http://{host}:{port}/moto-api/reset", timeout=5)  # forget the last test's files
    settings = {"BUCKET": "caspian", "ENDPOINT": f"http://{host}:{port}", "REGION": "auto",
                "ACCESS_KEY_ID": "test-id", "SECRET_ACCESS_KEY": "test-secret"}
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    boto3.client("s3", endpoint_url=settings["ENDPOINT"], region_name="us-east-1", aws_access_key_id="test-id",
                 aws_secret_access_key="test-secret").create_bucket(Bucket="caspian")
    yield request.param
    server.stop()

def file(tmp_path, content):
    path = tmp_path / "new.tif"
    path.write_bytes(content)
    return path

def test_saved_bytes_come_back(storage, tmp_path):
    saved = files.save(file(tmp_path, b"radar" * 1000), "radar/2026/12/A.tif")
    assert saved == files.SavedFile("radar/2026/12/A.tif", hashlib.sha256(b"radar" * 1000).hexdigest(), 5000)
    with files.open_file("radar/2026/12/A.tif") as stored:
        assert stored.read() == b"radar" * 1000
        stored.seek(0)
        assert stored.read(5) == b"radar"
    assert (tmp_path / "images" / "radar").exists() == (storage == "folder")

def test_saving_the_same_file_again_is_fine(storage, tmp_path):
    first = files.save(file(tmp_path, b"same"), "radar/A.tif")
    assert files.save(file(tmp_path, b"same"), "radar/A.tif") == first

def test_a_stored_file_is_never_replaced(storage, tmp_path):
    files.save(file(tmp_path, b"first"), "radar/A.tif")
    with pytest.raises(files.FileError, match="already holds another file"):
        files.save(file(tmp_path, b"other"), "radar/A.tif")
    with files.open_file("radar/A.tif") as stored:
        assert stored.read() == b"first"

def test_missing_file_is_a_clear_error(storage):
    with pytest.raises(files.FileError, match="radar/none.tif"):
        files.open_file("radar/none.tif")

def test_storage_can_be_checked_before_use(storage, monkeypatch):
    files.check()
    if storage == "bucket":
        monkeypatch.setenv("BUCKET", "misspelled")
        with pytest.raises(files.FileError):
            files.check()

def test_unreachable_bucket_does_not_show_the_key(tmp_path, monkeypatch):
    for name, value in {"BUCKET": "caspian", "ENDPOINT": "http://127.0.0.1:1", "REGION": "auto",
                        "ACCESS_KEY_ID": "test-id", "SECRET_ACCESS_KEY": "s3cret-word"}.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(files.FileError) as failure:
        files.save(file(tmp_path, b"x"), "radar/A.tif")
    assert "s3cret" not in str(failure.value) and "test-id" not in str(failure.value)

def test_bucket_name_goes_into_the_host_name(monkeypatch):
    for name, value in {"BUCKET": "caspian", "ENDPOINT": "https://t3.storageapi.dev", "REGION": "auto",
                        "ACCESS_KEY_ID": "test-id", "SECRET_ACCESS_KEY": "test-secret"}.items():
        monkeypatch.setenv(name, value)
    client, bucket = files._bucket()
    address = client.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": "radar/A.tif"})
    assert address.startswith("https://caspian.t3.storageapi.dev/radar/A.tif?")

def test_images_need_a_place_that_someone_chose(tmp_path, monkeypatch):
    for name in ("BUCKET", "IMAGE_DIR"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(files.FileError, match="Neither BUCKET nor IMAGE_DIR is set"):
        files.check()
    with pytest.raises(files.FileError, match="Neither BUCKET nor IMAGE_DIR is set"):
        files.save(file(tmp_path, b"x"), "radar/A.tif")

def test_badly_written_bucket_address_is_a_clear_error(monkeypatch):
    for name, value in {"BUCKET": "caspian", "ENDPOINT": "t3.storageapi.dev", "REGION": "auto",
                        "ACCESS_KEY_ID": "test-id", "SECRET_ACCESS_KEY": "s3cret-word"}.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(files.FileError, match="ENDPOINT must be an address that starts with https://") as failure:
        files.check()
    assert "s3cret" not in str(failure.value)
