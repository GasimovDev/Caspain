"""
Asks the Copernicus Data Space catalogue which Sentinel-1 radar images exist.

The catalogue is public, so this needs no login. It only lists images. Their pixels are
downloaded in radar.py.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Tuple
from urllib.parse import urlparse

import numpy as np
import requests

from src.area.area import sea_part, watched_area

logger = logging.getLogger("Catalogue")

SEARCH_URL = "https://stac.dataspace.copernicus.eu/v1/search"
PAGE_SIZE = 200
MAX_PAGES = 100
TRIES = 3
TIMEOUT = (10, 60)  # seconds to connect, seconds to answer

FIRST_LOOK_BACK = timedelta(hours=48)
# Images appear in the catalogue hours after they were taken, so look again at days
# that were already searched.
OVERLAP = timedelta(days=3)

PRODUCT_NAME = re.compile(r"S1[A-Z]_IW_GRDH_1S[A-Z]{2}(_\d{8}T\d{6}){2}_[0-9A-F]{6}_[0-9A-F]{6}_[0-9A-F]{4}(_COG)?")


class CatalogueError(RuntimeError):
    """The catalogue gave no usable answer."""


@dataclass(frozen=True)
class CatalogueImage:
    image_id: str
    platform: str
    captured_at: datetime
    capture_ended_at: datetime
    published_at: Optional[datetime]
    orbit_direction: Optional[str]
    relative_orbit: Optional[int]
    footprint: Dict[str, Any]
    sea_area_km2: float


class Found(NamedTuple):
    images: List[CatalogueImage]
    unreadable: int  # entries of the catalogue that we could not understand


def search_window(last_success: Optional[datetime], now: datetime) -> Tuple[datetime, datetime]:
    """The capture times to search, given when the last successful search was."""
    start = now - FIRST_LOOK_BACK if last_success is None else last_success - OVERLAP
    return start, now


def _ask(session: Any, url: str, body: Dict[str, Any]) -> Dict[str, Any]:
    problem = ""
    for attempt in range(TRIES):
        if attempt:
            time.sleep(2 ** (attempt - 1))
        try:
            answer = session.post(url, json=body, timeout=TIMEOUT)
            if answer.status_code == 200:
                return answer.json()
            problem = f"HTTP {answer.status_code}"
            if answer.status_code < 500 and answer.status_code != 429:
                break
        except requests.RequestException as exc:  # also raised for an answer that is not JSON
            problem = type(exc).__name__
    raise CatalogueError(f"The Copernicus catalogue did not answer: {problem}")


def _pages(session: Any, body: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    url = SEARCH_URL
    for _ in range(MAX_PAGES):
        page = _ask(session, url, body)
        yield page
        link = next((l for l in page.get("links", []) if l.get("rel") == "next"), None)
        if link is None:
            return
        url, body = link.get("href", ""), link.get("body")
        parts = urlparse(url)
        if parts.scheme != "https" or parts.hostname != urlparse(SEARCH_URL).hostname or not body:
            raise CatalogueError("The Copernicus catalogue gave an unexpected link to the next page")
    raise CatalogueError(f"The Copernicus catalogue gave more than {MAX_PAGES} pages")


def _time(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def _read(entry: Dict[str, Any]) -> Optional[CatalogueImage]:
    """The image in one catalogue entry, or None if it is not one that we watch."""
    known = entry["properties"]
    if known["sar:instrument_mode"] != "IW" or not {"VV", "VH"} <= set(known["sar:polarizations"]):
        return None
    if not PRODUCT_NAME.fullmatch(entry["id"]):
        raise ValueError("unexpected product name")
    sea = sea_part(entry["geometry"])
    if sea is None:
        return None
    return CatalogueImage(
        image_id=entry["id"],
        platform=known["platform"],
        captured_at=_time(known["start_datetime"]),
        capture_ended_at=_time(known["end_datetime"]),
        published_at=_time(known["published"]) if known.get("published") else None,
        orbit_direction=known.get("sat:orbit_state"),
        relative_orbit=known.get("sat:relative_orbit"),
        footprint=entry["geometry"],
        sea_area_km2=sea.area_km2,
    )


def find_images(start: datetime, end: datetime, session: Any = None) -> Found:
    """All radar images taken between two times that show enough of the watched sea.

    If entries cannot be read and no image is left, the format of the catalogue has probably
    changed. That is an error, so that nobody takes it for a quiet day.
    """
    points = np.vstack([np.array(ring) for polygon in watched_area()["coordinates"] for ring in polygon])
    times = "/".join(t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") for t in (start, end))
    body = {
        "collections": ["sentinel-1-grd"],
        "bbox": [*points.min(axis=0).tolist(), *points.max(axis=0).tolist()],
        "datetime": times,
        "limit": PAGE_SIZE,
    }
    images, unreadable = [], 0
    for page in _pages(session or requests.Session(), body):
        for entry in page.get("features", []):
            try:
                image = _read(entry)
            except (KeyError, TypeError, ValueError) as exc:
                logger.error(f"Catalogue entry {entry.get('id')!r} cannot be read: {exc!r}")
                unreadable += 1
                continue
            if image is not None:
                images.append(image)
    if unreadable and not images:
        raise CatalogueError(f"The Copernicus catalogue may have changed: {unreadable} entries could not be read")
    return Found(images, unreadable)
