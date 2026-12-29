"""Key checks for the addresses that change data, take images, or show who said what."""

from __future__ import annotations

import logging
import os
import re
import secrets
from typing import Callable, Dict, List, Optional

from fastapi import Header, HTTPException, Security
from fastapi.security import APIKeyHeader

logger = logging.getLogger("LogicAPI_Keys")


def require_admin_key(x_api_key: Optional[str] = Header(default=None)) -> None:
    """Allows the request only if X-API-Key matches the ADMIN_API_KEY setting."""
    expected = os.environ.get("ADMIN_API_KEY", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Admin access is not set up on this server.")
    # Compared as bytes: compare_digest raises on text with non-English characters.
    if not secrets.compare_digest((x_api_key or "").encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Admin key missing or wrong.")


# In /docs these show the button "Authorize", where a person pastes a key.
_reviewer_header = APIKeyHeader(name="X-API-Key", scheme_name="Reviewer key", auto_error=False,
                                description="Your own key. It says who you are, so please do not share it.")
_satellite_header = APIKeyHeader(name="X-API-Key", scheme_name="Satellite key", auto_error=False,
                                 description="The key of one satellite. It decides under which name its images are kept.")


class _BadSetting(ValueError):
    """What is wrong with a setting. It never quotes the setting, which may hold a key in the wrong place."""


def _setting(name: str) -> str:
    return os.environ.get(name, "").strip()


def _named_keys(setting: str, *others: str) -> Dict[str, str]:
    """The names and their keys in a setting written as name:key,name:key.

    A key that is also in one of the `others` is refused, because it would open two doors.
    """
    if not _setting(setting):
        raise _BadSetting(f"{setting} is not set.")
    # The other settings may be wrong themselves, so they are read without any rules.
    elsewhere = {key: other for other in others
                 for key in [_setting(other), *(part.partition(":")[2].strip() for part in _setting(other).split(","))]}
    found: Dict[str, str] = {}
    for number, part in enumerate(_setting(setting).split(","), start=1):
        name, colon, key = (piece.strip() for piece in part.partition(":"))
        if not part.strip():
            problem = "is empty. There is a comma too many"
        elif not colon:
            problem = "is not written as name:key"
        elif not re.fullmatch(r"[A-Za-z0-9_-]{1,30}", name):
            problem = "has a name that is not 1 to 30 letters, digits, - or _"
        elif not re.fullmatch(r"[!-~]{20,}", key):
            problem = "has a key that is shorter than 20 characters, or has a space or a non-English character in it"
        elif name.lower() in (other.lower() for other in found):
            problem = "has the same name as another part"
        elif key in elsewhere:
            problem = f"has the same key as {elsewhere[key]}"
        elif key in found.values():
            problem = "has the same key as another part"
        else:
            found[name] = key
            continue
        raise _BadSetting(f"{setting} cannot be used. Part {number} {problem}.")
    return found


def _reviewers() -> Dict[str, str]:
    return _named_keys("REVIEWER_KEYS", "ADMIN_API_KEY")


def _satellites() -> Dict[str, str]:
    found = _named_keys("SATELLITE_KEYS", "ADMIN_API_KEY", "REVIEWER_KEYS")
    for number, name in enumerate(found, start=1):
        if name.lower().startswith("sentinel-1"):
            raise _BadSetting(f"SATELLITE_KEYS cannot be used. Part {number} has a name that starts with sentinel-1. "
                              "Those are the images we fetch ourselves.")
    return found


def satellites_with_a_key() -> List[str]:
    """The satellites that can send images right now."""
    return [] if sending_problem() else list(_satellites())


def _problem(read: Callable[[], Dict[str, str]]) -> Optional[str]:
    try:
        read()
    except _BadSetting as exc:
        return str(exc)
    return None


def reviewing_problem() -> Optional[str]:
    """Why nobody can answer on this server, or None if reviewing is set up. Safe to log."""
    return _problem(_reviewers)


def sending_problem() -> Optional[str]:
    """Why no satellite can send images to this server, or None if sending is set up. Safe to log."""
    return _problem(_satellites)


def _name_of(key: Optional[str], read: Callable[[], Dict[str, str]], what: str, who: str) -> str:
    """The name that belongs to this key."""
    try:
        known = read()
    except _BadSetting as exc:
        logger.warning(f"{what} is not set up. {exc}")
        raise HTTPException(status_code=503, detail=f"{what} is not set up on this server.") from None
    given = (key or "").encode("utf-8")
    names = [name for name, expected in known.items() if secrets.compare_digest(given, expected.encode("utf-8"))]
    if not names:
        raise HTTPException(status_code=401, detail=f"{who} key missing or wrong.")
    return names[0]


def require_reviewer(key: Optional[str] = Security(_reviewer_header)) -> str:
    """The name of the reviewer whose key is in X-API-Key."""
    return _name_of(key, _reviewers, "Reviewing", "Reviewer")


def require_satellite(key: Optional[str] = Security(_satellite_header)) -> str:
    """The name of the satellite whose key is in X-API-Key."""
    return _name_of(key, _satellites, "Sending images", "Satellite")
