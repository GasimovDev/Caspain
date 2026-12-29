"""
Takes in one radar image from the owner of another satellite.

The key and everything that is said about the file are checked before the file is read, so a
wrong call costs its sender no upload. The file waits in a temporary folder that is always
removed. What stays is our own copy on the 40 m grid.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Mapping, Tuple

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request

from src.images import files
from src.images.received import VALUES, ReceivedError, place_on_grid, received_id
from src.storage.db import Database

logger = logging.getLogger("LogicAPI_Sending")

MOST_BYTES = 1_000_000_000
UPLOAD_SECONDS = 300               # Railway ends an upload after this time too
AT_ONCE = 1 << 20
FIRST_DAY = datetime(2021, 4, 1, tzinfo=timezone.utc)      # there is no wind in our archive before it
CLOCKS_DIFFER = timedelta(minutes=5)
POLARISATIONS = ("VV", "HH")

_PARAMETERS = [
    ("captured_at", True, {"type": "string", "format": "date-time"}, "2026-12-28T02:43:53Z",
     "When the satellite took the image, with the time zone. We use the wind of that hour."),
    ("polarisation", True, {"type": "string", "enum": list(POLARISATIONS)}, "VV",
     "How the radar sent and received its waves. VV shows oil best. A camera image has none and cannot be used."),
    ("values", True, {"type": "string", "enum": list(VALUES)}, "amplitude",
     "What the numbers in the file are. With `power` the brightness is factor * number, with `amplitude` it is "
     "factor * number * number, and `db` is taken as it is."),
    ("factor", False, {"type": "number", "exclusiveMinimum": 0, "default": 1}, None,
     "The calibration number from the metadata of the image. Only with `power` and `amplitude`."),
    ("band", False, {"type": "integer", "minimum": 1, "default": 1}, None, "Which layer of the file to read."),
    ("noise_db", False, {"type": "number", "minimum": -60, "maximum": 0}, None,
     "Below this brightness the satellite sees only its own noise (NESZ), for example -22. Sea that is this dark is "
     "then left out instead of judged."),
]

# How /docs shows the call. The file is the plain body, so FastAPI cannot describe it by itself.
DESCRIPTION = {
    "parameters": [{"name": name, "in": "query", "required": required, "schema": schema, "description": text,
                    **({"example": example} if example else {})}
                   for name, required, schema, example, text in _PARAMETERS],
    "requestBody": {"required": True, "description": "One GeoTIFF, up to 1 GB.",
                    "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}},
}
RESPONSES: Dict[Any, Dict[str, Any]] = {
    200: {"description": "We have this image already. Nothing changed."},
    201: {"description": "The image is stored, and its check for possible slicks waits."},
    401: {"description": "The satellite key is missing or wrong."},
    408: {"description": "The upload took too long."},
    413: {"description": "The file is too large."},
    422: {"description": "The image or the call cannot be used. `detail` is a sentence that says what to change."},
    500: {"description": "Something went wrong on the server. Its log has the details."},
    503: {"description": "Another image is being taken in (try again after `Retry-After` seconds), or sending images is "
                         "not set up on this server, or it has no room for the file."},
}

# Converting an image needs a good part of the memory of a small server.
_one_at_a_time = threading.Lock()


def _wrong(sentence: str) -> HTTPException:
    return HTTPException(status_code=422, detail=sentence)


def _captured_at(text: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise _wrong("captured_at must be a time with its zone, such as 2026-12-28T02:43:53Z. In a web address, + is "
                     "written as %2B.") from None
    if moment.tzinfo is None:
        raise _wrong("captured_at needs a time zone. For UTC, write Z at its end, as in 2026-12-28T02:43:53Z.")
    if moment < FIRST_DAY:
        raise _wrong(f"Images from before {FIRST_DAY:%-d %B %Y} cannot be checked, because we have no wind for them.")
    if moment > datetime.now(timezone.utc) + CLOCKS_DIFFER:
        raise _wrong("captured_at lies in the future. Please check the time and its zone.")
    return moment.astimezone(timezone.utc)


def _number(text: str) -> float:
    """NaN if it is not a number, so that every comparison with it fails."""
    try:
        return float(text)
    except ValueError:
        return math.nan


def read_call(query: Mapping[str, str]) -> Dict[str, Any]:
    """What the sender says about the file. The same image always gives the same values, however it was written."""
    names = [name for name, *_ in _PARAMETERS]
    for name in query:
        if name not in names:
            raise _wrong(f"There is no parameter {name[:40]}. There are {', '.join(names)}.")
    for name, required, *_ in _PARAMETERS:
        if required and not query.get(name, "").strip():
            raise _wrong(f"{name} is missing. It is needed for every image.")

    polarisation, values = query["polarisation"].strip().upper(), query["values"].strip().lower()
    if polarisation not in POLARISATIONS:
        raise _wrong("polarisation must be VV or HH. Images of other kinds of radar show oil too badly, and a camera "
                     "image cannot be used at all.")
    if values not in VALUES:
        raise _wrong("values must be db, power or amplitude.")

    factor = _number(query.get("factor", "1"))
    if not 0 < factor < math.inf:
        raise _wrong("factor must be a number above 0, such as 0.00000123.")
    if values == "db" and factor != 1:
        raise _wrong("With values=db the numbers are ready to use. Please leave factor out.")
    band = query.get("band", "1").strip()
    if not (band.isascii() and band.isdigit() and len(band) < 6 and int(band) > 0):
        raise _wrong("band must be the number of a layer in the file, starting at 1.")
    noise_db = _number(query["noise_db"]) if "noise_db" in query else None
    if noise_db is not None and not -60 <= noise_db <= 0:
        raise _wrong("noise_db must be a brightness between -60 and 0 dB, such as -22.")
    return {"captured_at": _captured_at(query["captured_at"].strip()), "polarisation": polarisation, "values": values,
            "factor": factor, "band": int(band), "noise_db": noise_db}


def _too_large() -> HTTPException:
    return HTTPException(status_code=413, detail=f"The file is larger than {MOST_BYTES / 1e9:g} GB. Please send it with "
                                                 "larger pixels, for example of 20 m.")


def _check_announced(headers: Mapping[str, str]) -> None:
    if headers.get("content-type", "").lower().startswith("multipart/"):
        raise _wrong("Please send the file itself as the body, not as a form. With curl that is -T image.tif.")
    size = headers.get("content-length", "")
    if size.isdigit() and int(size) > MOST_BYTES:
        raise _too_large()


def _no_storage(exc: Exception) -> HTTPException:
    logger.error(f"An image was refused. {exc}")
    return HTTPException(status_code=503, detail="This server cannot store images right now.")


async def _write(request: Request, target: Path) -> Tuple[str, int]:
    """Writes the body to a file while it arrives. Returns its SHA-256 and its size."""
    sha256, size, waiting = hashlib.sha256(), 0, bytearray()

    def keep(part: bytes) -> None:
        sha256.update(part)
        file.write(part)

    with target.open("wb") as file:
        async for part in request.stream():
            size += len(part)
            if size > MOST_BYTES:
                raise _too_large()
            waiting += part
            if len(waiting) >= AT_ONCE:
                await run_in_threadpool(keep, bytes(waiting))
                waiting.clear()
        await run_in_threadpool(keep, bytes(waiting))
    return sha256.hexdigest(), size


def _convert_and_store(sent: Path, sha256: str, satellite: str, told: Dict[str, Any], db: Database) -> Tuple[str, bool]:
    image_id = received_id(satellite, sha256, told)
    if db.image(image_id):
        return image_id, False
    grid = sent.with_name("grid.tif")
    placed = place_on_grid(sent, grid, values=told["values"], factor=told["factor"], band=told["band"],
                           image_id=image_id, polarisation=told["polarisation"])
    saved = files.save(grid, files.image_key(grid, image_id, told["captured_at"]))
    is_new = db.add_received({
        "image_id": image_id, "platform": satellite, "captured_at": told["captured_at"], "noise_db": told["noise_db"],
        "original_sha256": sha256, "footprint": placed.footprint, "sea_area_km2": placed.sea_area_km2,
        "valid_share": placed.valid_share, "sea_db": placed.sea_db}, saved, datetime.now(timezone.utc))
    return image_id, is_new


async def receive(request: Request, satellite: str, db: Database) -> Tuple[str, bool]:
    """Stores the image that this call brings. Returns its ID, and whether it is new.

    Everything that is wrong is raised as an HTTPException with one sentence for the sender.
    """
    told = read_call(request.query_params)
    _check_announced(request.headers)
    try:
        await run_in_threadpool(files.check)
    except files.FileError as exc:
        raise _no_storage(exc) from None
    if not _one_at_a_time.acquire(blocking=False):
        raise HTTPException(status_code=503, headers={"Retry-After": "30"},
                            detail="This server takes one image at a time, and another one is coming in. Please try "
                                   "again in 30 seconds.")
    try:
        with tempfile.TemporaryDirectory(prefix="sent-") as folder:
            sent = Path(folder) / "sent.tif"
            async with asyncio.timeout(UPLOAD_SECONDS):
                sha256, size = await _write(request, sent)
            image_id, is_new = await run_in_threadpool(_convert_and_store, sent, sha256, satellite, told, db)
    except TimeoutError:
        raise HTTPException(status_code=408, detail=f"The upload took longer than {UPLOAD_SECONDS / 60:.0f} minutes. "
                                                    "Please send the image with larger pixels, for example of 20 m.") from None
    except ClientDisconnect:
        logger.warning(f"The connection of {satellite} broke during an upload.")
        raise HTTPException(status_code=400, detail="The connection broke during the upload.") from None
    except ReceivedError as exc:
        logger.info(f"An image of {satellite} was refused. {exc}")
        raise _wrong(str(exc)) from None
    except (files.FileError, OSError) as exc:       # an OSError is most likely a full disk
        raise _no_storage(exc) from None
    except HTTPException:
        raise
    except Exception:
        logger.exception(f"An image of {satellite} could not be taken in.")
        raise HTTPException(status_code=500, detail="Something went wrong on this server, and the image was not stored. "
                                                    "Its log has the details.") from None
    finally:
        _one_at_a_time.release()
    logger.info(f"{image_id} {'stored' if is_new else 'was here already'}. {size / 1e6:.1f} MB were sent.")
    return image_id, is_new
