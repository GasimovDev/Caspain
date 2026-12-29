"""
Names the likely type of finds again when something new was seen.

A find from radar in the night gets its photo and its daily map hours later. So after each image,
photo or map, all finds of about that time are compared with all photos and maps of about their time.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from rasterio.errors import RasterioError
from rasterio.io import MemoryFile
from rasterio.warp import transform_geom

from src.area.area import CRS
from src.area.outlines import inside, overlap
from src.detection import day_map, photo
from src.detection.kind import ENOUGH_SEEN, likely_type
from src.images import files
from src.storage.db import Database

logger = logging.getLogger("Evidence")

APART = timedelta(hours=24)         # later the oil has moved
VIEWS = {"photo": photo.view, "map": day_map.view}


class _Stored:
    """The files of photos and maps, each read once."""

    def __init__(self) -> None:
        self._read: Dict[str, Optional[bytes]] = {}

    def look(self, image: Dict[str, Any], shape: Dict[str, Any]) -> Any:
        """What an image shows in an outline in metres, or None if it cannot be read."""
        name = image["image_id"]
        try:
            if name not in self._read:
                self._read[name] = None
                with files.open_file(image["file_key"]) as source:
                    content = source.read()
                if hashlib.sha256(content).hexdigest() != image["file_sha256"]:
                    raise files.FileError("The stored file has changed.")
                self._read[name] = content
            if self._read[name] is None:
                return None
            with MemoryFile(self._read[name]) as memory, memory.open(driver="GTiff") as file:
                return VIEWS[image["source"]](file, image["captured_at"], *inside(file, shape))
        except (files.FileError, RasterioError, KeyError) as exc:
            logger.warning(f"{name} says nothing about the finds: {type(exc).__name__}: {exc}")
            self._read[name] = None
            return None


def name_finds(db: Database, moment: datetime) -> int:
    """Names all finds of about this time that no person has answered yet. Returns how many there were."""
    finds = [find for find in db.finds_around(moment, APART) if find["state"] == "waiting"]
    stored = _Stored()
    for find in finds:
        views = db.views_around(find["captured_at"], APART)
        shape = transform_geom("EPSG:4326", CRS, find["outline"])
        db.name_type(find["patch_id"], likely_type(
            find["source"], *(_closest(views, source, find["outline"], shape, stored) for source in ("photo", "map")),
            network=find["network_agrees"]))
    return len(finds)


def _closest(views: List[Dict[str, Any]], source: str, outline: Dict[str, Any], shape: Dict[str, Any], stored: _Stored) -> Any:
    """What the photo or map that is closest in time and saw enough of the place shows there."""
    for image in views:
        if image["source"] == source and overlap(image["footprint"], outline):
            view = stored.look(image, shape)
            if view is not None and view.seen_share >= ENOUGH_SEEN:
                return view
    return None
