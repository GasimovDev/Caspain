"""The numbers of the forecast and the criticality that a person may want to change. They are in settings.json."""

import json
from pathlib import Path
from typing import Any, Dict

AFTER = (24, 48, 72, 168)       # the hours for which there are chances
FRAME_EVERY = 6                 # hours. A step must end at each of them
FACTORS = {"size", "distance", "coast_time", "place_time", "confidence"}


def checked(settings: Dict[str, Any]) -> Dict[str, Any]:
    """The settings, or an error that names the number with which the forecast would break or be wrong."""
    drift, criticality = settings["drift"], settings["criticality"]
    step, weights = drift["step_minutes"], criticality["weights"]
    for right, text in (
            (step in range(1, 61) and FRAME_EVERY * 60 % step == 0, "drift: step_minutes must be a whole number that divides 360, "
                                                                    "and 60 at most, like 15, 30 or 60"),
            (drift["runs"] in range(20, 1001), "drift: runs must be from 20 to 1000"),
            (drift["particles"] in range(1, 1001), "drift: particles must be from 1 to 1000"),
            (criticality["full_hours"] in AFTER, "criticality: full_hours must be 24, 48, 72 or 168"),
            (set(weights) == FACTORS and min(weights.values()) >= 0 < sum(weights.values()),
             f"criticality: weights must have {', '.join(sorted(FACTORS))}, none below 0 and not all 0")):
        if not right:
            raise ValueError(f"settings.json, {text}.")
    return settings


SETTINGS = checked(json.loads(Path(__file__).with_name("settings.json").read_text(encoding="utf-8")))
