"""Shared response shapes for the API."""

from __future__ import annotations

from typing import Any, Dict


def not_available(data_type: str, reason: str, **empty: Any) -> Dict[str, Any]:
    """Answer for a panel that has no measured data behind it yet.

    `empty` keeps the field names the frontend already reads, with empty values.
    """
    return {"status": "not_available", "data_type": data_type, "reason": reason, **empty}
