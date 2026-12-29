"""
Keeps the image files: in the storage bucket, or in a folder when no bucket is set.

The settings have the names that a Railway bucket gives them: BUCKET, ENDPOINT, REGION,
ACCESS_KEY_ID and SECRET_ACCESS_KEY. Without BUCKET, files go to the folder IMAGE_DIR.
One of the two must be set, so that nobody keeps images in a place that is wiped by accident.
A stored file is never replaced.
"""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Optional, Tuple

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


class FileError(RuntimeError):
    """A file could not be stored or read. The message is safe to log."""


@dataclass(frozen=True)
class SavedFile:
    key: str
    sha256: str
    bytes: int


def _bucket() -> Optional[Tuple[Any, str]]:
    name = os.environ.get("BUCKET", "").strip()
    if not name:
        return None
    # Railway wants the bucket's name in the host name, and like other services outside
    # Amazon it may not know the newer checksum headers.
    config = Config(connect_timeout=10, read_timeout=60, retries={"mode": "standard", "max_attempts": 3},
                    s3={"addressing_style": "virtual"},
                    request_checksum_calculation="when_required", response_checksum_validation="when_required")
    try:
        client = boto3.client(
            "s3", config=config, endpoint_url=os.environ.get("ENDPOINT") or None,
            region_name=os.environ.get("REGION") or None,
            aws_access_key_id=os.environ.get("ACCESS_KEY_ID"),
            aws_secret_access_key=os.environ.get("SECRET_ACCESS_KEY"))
    except ValueError:
        raise FileError("ENDPOINT must be an address that starts with https://") from None
    return client, name


def _local_path(key: str) -> Path:
    folder = os.environ.get("IMAGE_DIR", "").strip()
    if not folder:
        raise FileError("Neither BUCKET nor IMAGE_DIR is set, so there is no place to keep images.")
    return Path(folder) / key


def _digests(path: Path) -> Tuple[str, str]:
    """SHA-256 as text, and MD5 in the form that lets a bucket check what arrived."""
    sha256, md5 = hashlib.sha256(), hashlib.md5(usedforsecurity=False)
    with path.open("rb") as source:
        while chunk := source.read(1 << 20):
            sha256.update(chunk)
            md5.update(chunk)
    return sha256.hexdigest(), base64.b64encode(md5.digest()).decode()


def checksum(path: Path) -> str:
    return _digests(path)[0]


def image_key(path: Path, image_id: str, captured_at: datetime, folder: str = "radar") -> str:
    """Where an image on our grid is kept. With the checksum in the name, a second try is never in the way
    of a first one that was saved but not noted in the database."""
    return f"{folder}/{captured_at.astimezone(timezone.utc):%Y/%m}/{image_id}-{checksum(path)[:12]}.tif"


def _is_missing(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound")


def _bucket_error(exc: Exception) -> FileError:
    code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else type(exc).__name__
    return FileError(f"The storage bucket did not accept the request: {code}")


def check() -> None:
    """Raises FileError if files cannot be stored right now."""
    bucket = _bucket()
    try:
        if bucket:
            bucket[0].list_objects_v2(Bucket=bucket[1], MaxKeys=1)
        else:
            _local_path("").mkdir(parents=True, exist_ok=True)
    except (BotoCoreError, ClientError) as exc:
        raise _bucket_error(exc) from None
    except OSError as exc:
        raise FileError(f"The image folder cannot be used: {type(exc).__name__}") from None


def save(path: Path, key: str) -> SavedFile:
    """Stores a file under a key. Doing it twice is fine, replacing a file is not."""
    sha256, md5 = _digests(path)
    saved = SavedFile(key, sha256, path.stat().st_size)
    if bucket := _bucket():
        client, name = bucket
        try:
            stored = _stored_sha256(client, name, key)
            if stored is None:
                with path.open("rb") as body:
                    client.put_object(Bucket=name, Key=key, Body=body, ContentMD5=md5,
                                      ContentType="image/tiff", Metadata={"sha256": sha256})
        except (BotoCoreError, ClientError) as exc:
            raise _bucket_error(exc) from None
    else:
        target = _local_path(key)
        stored = _digests(target)[0] if target.exists() else None
        if stored is None:
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + ".part")
            shutil.copyfile(path, partial)
            partial.replace(target)  # so that a half-copied file never has the real name
    if stored not in (None, sha256):
        raise FileError(f"{key} already holds another file")
    return saved


def _stored_sha256(client: Any, bucket: str, key: str) -> Optional[str]:
    try:
        return client.head_object(Bucket=bucket, Key=key)["Metadata"].get("sha256", "unknown")
    except ClientError as exc:
        if _is_missing(exc):
            return None
        raise


def open_file(key: str) -> BinaryIO:
    """A stored file, opened for reading. The caller closes it."""
    bucket = _bucket()
    if bucket is None:
        try:
            return _local_path(key).open("rb")
        except FileNotFoundError:
            raise FileError(f"There is no stored file {key}") from None
    client, name = bucket
    copy = tempfile.TemporaryFile()
    try:
        client.download_fileobj(name, key, copy)
    except (BotoCoreError, ClientError) as exc:
        copy.close()
        if isinstance(exc, ClientError) and _is_missing(exc):
            raise FileError(f"There is no stored file {key}") from None
        raise _bucket_error(exc) from None
    copy.seek(0)
    return copy
