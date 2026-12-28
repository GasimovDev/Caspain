"""Key checks for the addresses that change data or show who said what."""

from __future__ import annotations

import logging
import os
import re
import secrets
from typing import Dict, Optional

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


# In /docs this shows the button "Authorize", where a reviewer pastes the key.
_reviewer_header = APIKeyHeader(name="X-API-Key", scheme_name="Reviewer key", auto_error=False,
                                description="Your own key. It says who you are, so please do not share it.")


class _BadSetting(ValueError):
    """What is wrong with REVIEWER_KEYS. It never quotes the setting, which may hold a key in the wrong place."""


def _reviewers() -> Dict[str, str]:
    """The names in REVIEWER_KEYS, which is written as name:key,name:key, and their keys."""
    setting = os.environ.get("REVIEWER_KEYS", "").strip()
    if not setting:
        raise _BadSetting("REVIEWER_KEYS is not set.")
    admin, people = os.environ.get("ADMIN_API_KEY", "").strip(), {}
    for number, part in enumerate(setting.split(","), start=1):
        name, colon, key = (piece.strip() for piece in part.partition(":"))
        if not part.strip():
            problem = "is empty. There is a comma too many"
        elif not colon:
            problem = "is not written as name:key"
        elif not re.fullmatch(r"[A-Za-z0-9_-]{1,30}", name):
            problem = "has a name that is not 1 to 30 letters, digits, - or _"
        elif not re.fullmatch(r"[!-~]{20,}", key):
            problem = "has a key that is shorter than 20 characters, or has a space or a non-English character in it"
        elif name.lower() in (other.lower() for other in people):
            problem = "has the same name as another part"
        elif key == admin:
            problem = "has the same key as ADMIN_API_KEY"
        elif key in people.values():
            problem = "has the same key as another part"
        else:
            people[name] = key
            continue
        raise _BadSetting(f"REVIEWER_KEYS cannot be used. Part {number} {problem}.")
    return people


def reviewing_problem() -> Optional[str]:
    """Why nobody can answer on this server, or None if reviewing is set up. Safe to log."""
    try:
        _reviewers()
    except _BadSetting as exc:
        return str(exc)
    return None


def require_reviewer(key: Optional[str] = Security(_reviewer_header)) -> str:
    """The name of the reviewer whose key is in X-API-Key."""
    try:
        people = _reviewers()
    except _BadSetting as exc:
        logger.warning(f"An answer was refused. {exc}")
        raise HTTPException(status_code=503, detail="Reviewing is not set up on this server.") from None
    given = (key or "").encode("utf-8")
    names = [name for name, expected in people.items() if secrets.compare_digest(given, expected.encode("utf-8"))]
    if not names:
        raise HTTPException(status_code=401, detail="Reviewer key missing or wrong.")
    return names[0]
