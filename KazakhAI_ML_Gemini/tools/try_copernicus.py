"""
Asks the real Copernicus services for a little data and prints what comes back.

Run it when a new satellite appears, or when downloads fail and it is not clear why. It also
asks the global ocean model for currents, to see whether it covers the Caspian. It needs
CDSE_CLIENT_ID and CDSE_CLIENT_SECRET, costs about one processing unit and stores nothing:

    python tools/try_copernicus.py
"""

import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.warp import transform_geom

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.area.area import CRS, GRID_M, sea_mask, sea_part  # noqa: E402
from src.images.catalogue import find_images  # noqa: E402
from src.images.radar import RadarError, _Copernicus, _request, _unpack, to_db  # noqa: E402

BOX_M = 10_000
BOX_PIXELS = BOX_M // GRID_M
# One known image of a retired satellite, for the past spill that step 6 is checked against.
PAST = (datetime(2025, 8, 16, 2, 40, tzinfo=timezone.utc), datetime(2025, 8, 16, 2, 50, tzinfo=timezone.utc))
CURRENTS_URL = "https://wmts.marine.copernicus.eu/teroWmts"
CURRENTS_LAYER = "GLOBAL_ANALYSISFORECAST_PHY_001_024/cmems_mod_glo_phy-cur_anfc_0.083deg_P1D-m_202406/uo"
CURRENT_POINTS = {"Black Sea": (34.0, 43.0), "Caspian, north": (50.5, 45.5), "Caspian, middle": (51.0, 42.5),
                  "Caspian, south": (51.0, 39.0)}


def try_currents(session):
    """Prints yesterday's eastward surface current of the global ocean model at a few points."""
    day = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT00:00:00.000Z")
    zoom = 6
    for name, (lon, lat) in CURRENT_POINTS.items():
        column = (lon + 180) / 360 * 2 ** zoom
        row = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2 ** zoom
        answer = session.get(CURRENTS_URL, timeout=30, params={
            "SERVICE": "WMTS", "REQUEST": "GetFeatureInfo", "VERSION": "1.0.0", "LAYER": CURRENTS_LAYER,
            "TILEMATRIXSET": "EPSG:3857", "TILEMATRIX": zoom, "TILECOL": int(column), "TILEROW": int(row),
            "I": int(column % 1 * 256), "J": int(row % 1 * 256), "INFOFORMAT": "application/json", "TIME": day})
        answer.raise_for_status()
        value = answer.json()["features"][0]["properties"]["value"]
        print(f"current, {name}: " + ("no value" if value is None else f"{value:.2f} m/s"))


def open_sea_box(image):
    """A 10 by 10 km box that is all watched sea and well inside the image, or None."""
    left, bottom, right, top = sea_part(image.footprint).bounds
    outline = transform_geom("EPSG:4326", CRS, image.footprint)
    for y in np.arange(bottom, top - BOX_M, BOX_M):
        for x in np.arange(left, right - BOX_M, BOX_M):
            box = (float(x), float(y), float(x + BOX_M), float(y + BOX_M))
            around = from_origin(x - BOX_M, y + 2 * BOX_M, BOX_M / 10, BOX_M / 10)
            inside = geometry_mask([outline], (30, 30), around, invert=True, all_touched=False).all()
            if inside and sea_mask(box).all():
                return box
    return None


def try_image(service, image):
    box = open_sea_box(image)
    if box is None:
        return None
    spent = service.units_spent
    row = {"captured_at": image.captured_at, "capture_ended_at": image.capture_ended_at}
    pixels, products = _unpack(service.process(_request(row, box)), (BOX_PIXELS, BOX_PIXELS))
    vv, vh = to_db(pixels)
    power = 10 ** (vv / 10)
    print(f"{image.image_id}\n"
          f"  source      {', '.join(products) or 'none'}\n"
          f"  valid       {np.mean(pixels[0] > 0):.1%}\n"
          f"  VV, VH      {np.nanmedian(vv):.1f} dB, {np.nanmedian(vh):.1f} dB (medians)\n"
          f"  speckle     {np.nanmean(power) ** 2 / np.nanvar(power):.0f} looks\n"
          f"  units       {service.units_spent - spent:.2f}")
    return True


def main():
    now = datetime.now(timezone.utc)
    recent = sorted(find_images(now - timedelta(days=14), now).images, key=lambda i: i.captured_at, reverse=True)
    choices = {name: [i for i in recent if i.platform == name] for name in sorted({i.platform for i in recent})}
    choices["the past image"] = find_images(*PAST).images
    session = requests.Session()
    try_currents(session)
    failed = False
    try:
        service = _Copernicus(session)
        for name, images in choices.items():
            if not any(try_image(service, image) for image in images):
                print(f"{name}: no image with a box of open sea")
                failed = True
    except RadarError as exc:
        sys.exit(str(exc))
    sys.exit(failed)


if __name__ == "__main__":
    main()
