"""
What a person says about a possible slick, and the incidents that follow from it.

An incident is never written by hand. It is built from the finds whose latest answer
is "oil", and built again after every answer.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any, Dict, Optional

from src.storage.db import LOCK_REVIEW, SAME_PASS, Database

ANSWERS = ("oil", "not_oil", "unsure")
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

    With "oil", `incident_id` names the incident that the find is a piece of. Without it the find
    goes back to the incident it was in last, or gets one of its own.

    Returns the find as `candidate`, and as `incident` the one it belongs to now, or None.
    """
    if answer not in ANSWERS:
        raise ReviewError(422, f"The answer must be one of: {', '.join(ANSWERS)}.")
    if incident_id is not None and answer != "oil":
        raise ReviewError(422, "Only a find that is oil can belong to an incident.")
    note = _checked_note(note)
    with db.transaction(lock=LOCK_REVIEW):
        find = db.candidate(patch_id)
        if find is None:
            raise ReviewError(404, no_such_find(patch_id))
        belongs_to = None
        if answer == "oil":
            belongs_to = _incident_for(db, find, incident_id)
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


def _incident_for(db: Database, find: Dict[str, Any], wanted: Optional[str]) -> str:
    own = f"SLICK-{find['captured_at']:%Y%m%d}-{find['patch_id']}"
    if wanted is None:
        before = (row["incident_id"] for row in db.reviews_of(find["patch_id"]))
        return next((name for name in before if name), own)
    if wanted == own:
        return own
    incident = db.incident_by_id(wanted) if re.fullmatch(r"SLICK-[0-9]{8}-[0-9]+", wanted) else None
    if incident is None:
        raise ReviewError(404, "There is no incident with this ID.")
    if db.image(incident["image_id"])["platform"] != find["platform"]:
        raise ReviewError(409, "This find is from another satellite than the incident. The same slick would count twice, "
                               "so only pieces from one satellite can be joined.")
    times = [incident["detected_at"], *(piece["captured_at"] for piece in db.patches_of_incident(wanted))]
    if any(abs(time - find["captured_at"]) > SAME_PASS for time in times):
        raise ReviewError(409, "This find is from another time than the incident. Only pieces that the satellite saw "
                               "on the same pass, within 10 minutes, can be joined.")
    return wanted


def _rebuild(db: Database, incident_id: str) -> None:
    """Writes an incident from its pieces. Without any it is withdrawn, and keeps its last values."""
    pieces = db.patches_of_incident(incident_id)
    if not pieces:
        db.withdraw_incident(incident_id)
        return
    largest, latest = pieces[0], max(pieces, key=lambda piece: piece["review_id"])
    db.upsert_incident({
        "incident_id": incident_id,
        "status": "confirmed",
        "location_name": f"{largest['centre_lat']:.2f} N, {largest['centre_lon']:.2f} E",
        "coordinates_lat": largest["centre_lat"],
        "coordinates_lon": largest["centre_lon"],
        "pollution_type": "oil_hydrocarbon",
        "size_km2": round(sum(piece["area_km2"] for piece in pieces), 2),
        "image_id": largest["image_id"],
        "detected_at": largest["captured_at"],
        "confirmed_by": latest["reviewer"],
        "confirmed_at": latest["reviewed_at"],
    })
