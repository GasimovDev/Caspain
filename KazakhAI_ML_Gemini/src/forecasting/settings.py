"""The numbers of the forecast and the criticality that a person may want to change. They are in settings.json."""

import json
from pathlib import Path

SETTINGS = json.loads(Path(__file__).with_name("settings.json").read_text(encoding="utf-8"))
