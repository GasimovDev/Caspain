"""
Fetches a small map of chlorophyll and mud for every third day of 2025 and 2026. They say what is normal.

    python maps/history.py <folder>        needs CDSE_CLIENT_ID and CDSE_CLIENT_SECRET, about 60 units

Days that are there already are not fetched again.
"""

from __future__ import annotations

import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "KazakhAI_ML_Gemini"))
from src.images.ocean_colour import NORMAL_STEP_M, fetch_colour  # noqa: E402
from src.images.radar import RadarError  # noqa: E402

FIRST, LAST, EVERY = date(2025, 1, 1), date(2026, 12, 28), 3


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    days = [FIRST + timedelta(days=n) for n in range(0, (LAST - FIRST).days + 1, EVERY)]
    missing = [day for day in days if not (folder / f"{day}.npz").exists()]

    def one(day: date) -> float:
        try:
            found = fetch_colour(day, NORMAL_STEP_M)
        except RadarError as exc:                       # some files are missing in the archive of Copernicus
            print(day, "left out:", str(exc)[:80], flush=True)
            return exc.units_spent
        np.savez_compressed(folder / f"{day}.npz", chlorophyll=found.chlorophyll, mud=found.mud, light=found.light.astype(np.float16))
        time.sleep(1)
        return found.units_spent

    with ThreadPoolExecutor(4) as pool:
        units = 0.0
        for number, spent in enumerate(pool.map(one, missing), 1):
            units += spent
            if number % 25 == 0:
                print(number, "of", len(missing), "days,", round(units, 1), "units", flush=True)
    print("done,", round(units, 1), "units")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
