"""
What a person says about a possible slick, and the incidents that follow from it.

An incident is never written by hand. It is built from the finds whose latest answer is "oil",
"algae" or "muddy_water", and built again after every answer. It never mixes these three.

Radar, a photo and a daily map can show the same thing. Then all their finds belong to one
incident, and its size is that of the satellite that saw most of it, never the sum.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any, Dict, Optional

from src.area.outlines import overlap
from src.storage.db import ANSWERS, LOCK_REVIEW, SAME_DAY, SAME_PASS, Database

# The answers that make an incident: how its ID begins, and what the API calls the type.
MAKES_INCIDENT = {"oil": ("SLICK", "oil_hydrocarbon"), "algae": ("ALGAE", "algal_bloom"),
                  "muddy_water": ("MUD", "river_sediment")}
INCIDENT_ID = re.compile("(SLICK|ALGAE|MUD)-[0-9]{8}-[0-9]+")
LONGEST_NOTE = 1000


class ReviewError(Exception):
    """The answer was refused. `status` is the HTTP code, and the message is safe to show."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def no_such_find(patch_id: int) -> str:
    return (f"There is no find {patch_id}. If you had it open, its image was looked through again and the find was "
            "replaced. Load the list again.")


def review(db: Database, patch_id: int, reviewer: str, answer: str, note: Optional[str],
           incident_id: Optional[str], now: datetime) -> Dict[str, Any]:
    """Stores one answer, and brings the incidents that it touches up to date.

    With "oil", "algae" or "muddy_water", `incident_id` names the incident that the find is a piece of.
    Without it the find goes back to the incident it was in last. If it never was in one, it joins the one
    that another satellite saw at the same place on the same day, or gets one of its own.

    Returns the find as `candidate`, and as `incident` the one it belongs to now, or None.
    """
    if answer not in ANSWERS:
        raise ReviewError(422, f"The answer must be one of: {', '.join(ANSWERS)}.")
    if incident_id is not None and answer not in MAKES_INCIDENT:
        raise ReviewError(422, "Only a find that is oil, algae or muddy water can belong to an incident.")
    note = _checked_note(note)
    with db.transaction(lock=LOCK_REVIEW):
        find = db.candidate(patch_id)
        if find is None:
            raise ReviewError(404, no_such_find(patch_id))
        belongs_to = None
        if answer in MAKES_INCIDENT:
            belongs_to = _incident_for(db, find, answer, incident_id)
        db.add_review(patch_id, reviewer, answer, note, belongs_to, now)
        for name in {find["incident_id"], belongs_to} - {None}:
            _rebuild(db, name)
        return {"candidate": db.candidate(patch_id), "incident": belongs_to and db.incident_by_id(belongs_to)}


def _checked_note(note: Optional[str]) -> Optional[str]:
    note = (note or "").strip()
    if len(note) > LONGEST_NOTE:
        raise ReviewError(422, f"The note is longer than {LONGEST_NOTE} characters.")
    # Cc are control characters. Cs are halves of characters, which the database cannot store.
    if any(unicodedata.category(c) in ("Cc", "Cs") and c not in "\r\n" for c in note):
        raise ReviewError(422, "The note has control characters. Only line breaks are allowed.")
    return note or None


def _incident_for(db: Database, find: Dict[str, Any], answer: str, wanted: Optional[str]) -> str:
    prefix = MAKES_INCIDENT[answer][0]
    own = f"{prefix}-{find['captured_at']:%Y%m%d}-{find['patch_id']}"
    if wanted is None:
        before = [row["incident_id"] for row in db.reviews_of(find["patch_id"])]
        beside = (row["incident_id"] for row in db.incidents_beside(find, answer) if overlap(row["outline"], find["outline"]))
        return next((name for name in before if name and name.startswith(prefix)), None) or next(beside, own)
    if wanted == own:
        return own
    incident = db.incident_by_id(wanted) if INCIDENT_ID.fullmatch(wanted) else None
    if incident is None:
        raise ReviewError(404, "There is no incident with this ID.")
    if not wanted.startswith(prefix):
        raise ReviewError(409, "This incident is of another type than your answer.")
    first = {"captured_at": incident["detected_at"], "platform": db.image(incident["image_id"])["platform"]}
    for piece in (first, *db.patches_of_incident(wanted)):
        apart = abs(piece["captured_at"] - find["captured_at"])
        if piece["platform"] == find["platform"] and apart > SAME_PASS:
            raise ReviewError(409, "This find is from another time than the incident. Only pieces that the satellite saw "
                                   "on the same pass, within 10 minutes, can be joined.")
        if apart > SAME_DAY:
            raise ReviewError(409, "This find is from another day than the incident. Finds of different satellites can be "
                                   "joined within 24 hours.")
    return wanted


def _rebuild(db: Database, incident_id: str) -> None:
    """Writes an incident from its pieces. Without any it is withdrawn, and keeps its last values."""
    pieces = db.patches_of_incident(incident_id)
    if not pieces:
        db.withdraw_incident(incident_id)
        return
    latest = max(pieces, key=lambda piece: piece["review_id"])
    # Each satellite saw all of it, so only the pieces of one of them may be added up.
    size: Dict[str, float] = {}
    for piece in pieces:
        size[piece["platform"]] = size.get(piece["platform"], 0) + piece["area_km2"]
    best = max(size, key=lambda platform: size[platform])
    largest = next(piece for piece in pieces if piece["platform"] == best)
    db.upsert_incident({
        "incident_id": incident_id,
        "status": "confirmed",
        "location_name": f"{largest['centre_lat']:.2f} N, {largest['centre_lon']:.2f} E",
        "coordinates_lat": largest["centre_lat"],
        "coordinates_lon": largest["centre_lon"],
        "pollution_type": next(kind for prefix, kind in MAKES_INCIDENT.values() if incident_id.startswith(prefix)),
        "size_km2": round(size[best], 2),
        "image_id": largest["image_id"],
        "detected_at": largest["captured_at"],
        "confirmed_by": latest["reviewer"],
        "confirmed_at": latest["reviewed_at"],
    })
