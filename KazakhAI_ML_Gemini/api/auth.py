"""Key check for addresses that change data."""

from __future__ import annotations

import os
import secrets
from typing import Optional

from fastapi import Header, HTTPException


def require_admin_key(x_api_key: Optional[str] = Header(default=None)) -> None:
    """Allows the request only if X-API-Key matches the ADMIN_API_KEY setting."""
    expected = os.environ.get("ADMIN_API_KEY", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Admin access is not set up on this server.")
    # Compared as bytes: compare_digest raises on text with non-English characters.
    if not secrets.compare_digest((x_api_key or "").encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Admin key missing or wrong.")
