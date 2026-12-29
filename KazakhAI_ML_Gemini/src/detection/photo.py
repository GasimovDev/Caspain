"""
Looks through a colour photo with the trained network, which tells clean water, oil, algae, muddy
water, floating things, solid things and clouds apart.

A photo makes finds of algae where the water is normally clear, and of oil only if the network has a limit for it
(`oil_from`), which the first one has not. Muddy water is no find by itself, because the north and the
river mouths are always muddy: only the daily maps know what is normal. But the photo helps to
name the type of a find from radar or a map at the same place, so what it shows is kept as a small map.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import rasterio
from affine import Affine
from rasterio.features import shapes
from rasterio.transform import from_origin
from rasterio.warp import transform, transform_geom
from scipy import ndimage

from src.area.area import CRS, GRID_M, Bounds, sea_mask
from src.detection.check import LEAST_CHECKABLE, CheckResult, PossibleSlick
from src.detection.colour_map import usually_clear
from src.detection.kind import ALGAE, MUD, OIL, PhotoView, likely_type
from src.detection.network import Network, pieces
from src.detection.picture import draw_photo
from src.images.sentinel2 import Photo, read_details, read_photo, scene_from, watched_tiles

MOST_CLOUD = 80                 # percent of the tile. With more it is not even fetched
FINDS = {"oil": OIL, "algae": ALGAE}        # kinds of the network that make a find, and how we call them
NAMES = {**FINDS, "mud": MUD, "water": "water", "floating": "floating", "solid": "solid"}
NOT_SEEN = ("cloud",)
SHORE_MARGIN_M = 400            # the bottom and the waves at the beach confuse the network
SMALLEST_KM2 = 1.0
TOGETHER_M = 300                # pieces closer than this are one find


class _Light:
    """Gives the network one piece of a photo at a time.

    The network compares the colours in a piece with each other. So where the photo has no data, it gets the
    middle colour of the clear sea in this piece. With an invented colour it took whole pieces for oil.
    """

    def __init__(self, photo: Photo):
        self._photo = photo
        self.shape = photo.stored.shape

    def __getitem__(self, place: Tuple[slice, slice, slice]) -> np.ndarray:
        colours, clear = self._photo.bands(*place[1:]), self._photo.clear[place[1:]]
        for band in colours:
            unknown = np.isnan(band)
            if unknown.any():
                band[unknown] = np.median(band[clear & ~unknown]) if (clear & ~unknown).any() else 0
        return colours


def look_through(photo: Photo, network: Network, target: Path) -> CheckResult:
    """The finds in a photo. Writes what it shows, as a small map of kinds, to `target`."""
    watched = sea_mask(photo.bounds).repeat(GRID_M // photo.step_m, axis=0).repeat(GRID_M // photo.step_m, axis=1)
    size = 2 * round(SHORE_MARGIN_M / photo.step_m) + 1
    sea = ndimage.minimum_filter(watched, size, mode="nearest")
    seen = sea & photo.clear

    # 0 is not seen, 1 is the first kind of the network, and one more than the last means that it is not sure enough
    kinds = np.zeros(seen.shape, np.uint8)
    limits = {name: 100 * float(network.notes.get(f"{name}_from", "2")) for name in FINDS}     # without a limit it never counts
    chances = {name: np.zeros(seen.shape, np.uint8) for name in FINDS if name in network.kinds}
    for rows, columns, answer in pieces(network, _Light(photo), seen):
        kinds[rows, columns] = answer.argmax(axis=0) + 1
        for name, chance in chances.items():
            number = network.kinds.index(name)
            chance[rows, columns] = np.round(answer[number] * 100)
            kinds[rows, columns][(kinds[rows, columns] == number + 1) & (chance[rows, columns] < limits[name])] = len(network.kinds) + 1
    hidden = [network.kinds.index(name) + 1 for name in NOT_SEEN if name in network.kinds]
    seen &= ~np.isin(kinds, hidden)
    kinds[~seen] = 0
    _save(kinds, photo, network, target)
    if "algae" in chances:                  # plants on the bottom of the shallow, muddy north look like a bloom
        chances["algae"][~usually_clear(photo.bounds, photo.step_m, photo.scene.captured_at.month)] = 0

    places = []
    for name, chance in chances.items():
        places += [(name, *place) for place in _outline(np.where(seen, chance, 0), limits[name], photo)]
    watched_count, sea_count = max(1, int(watched.sum())), int(sea.sum())
    share = float(seen.sum() / watched_count)
    left_out = {"shore": round(1 - sea_count / watched_count, 3), "clouds": round((sea_count - int(seen.sum())) / watched_count, 3)}
    del kinds, chances, watched, sea, seen
    finds = _on_the_map(photo, places)
    result = "possible_slicks" if finds else "nothing_found" if share >= LEAST_CHECKABLE else "not_reliable"
    return CheckResult(result=result, checkable_share=round(share, 3), left_out=left_out, wind_low_ms=None, wind_high_ms=None,
                       weather_source=None, detector=network.name, patches=finds)


def check_photo(image_id: str, network: Network, folder: Path, target: Path) -> CheckResult:
    """Fetches a photo into `folder` and looks through it. Raises PhotoError if it cannot be fetched."""
    scene = scene_from(image_id)
    details, bounds = read_details(scene), watched_tiles()[scene.tile]
    if details.cloud_percent > MOST_CLOUD:
        shape = round((bounds[3] - bounds[1]) / GRID_M), round((bounds[2] - bounds[0]) / GRID_M)
        _write(np.zeros(shape, np.uint8), bounds, image_id, network, target)
        return CheckResult(result="not_reliable", checkable_share=0.0, left_out={"clouds": 1.0}, wind_low_ms=None,
                           wind_high_ms=None, weather_source=None, detector=network.name, patches=[])
    return look_through(read_photo(scene, details, bounds, folder), network, target)


def _save(kinds: np.ndarray, photo: Photo, network: Network, target: Path) -> None:
    by = GRID_M // photo.step_m
    _write(kinds[::by, ::by], photo.bounds, photo.scene.photo_id, network, target)


def _write(kinds: np.ndarray, bounds: Bounds, image_id: str, network: Network, target: Path) -> None:
    with rasterio.open(target, "w", driver="GTiff", width=kinds.shape[1], height=kinds.shape[0], count=1, dtype="uint8", crs=CRS,
                       transform=from_origin(bounds[0], bounds[3], GRID_M, GRID_M), nodata=0, compress="deflate",
                       tiled=True, blockxsize=256, blockysize=256) as file:
        file.update_tags(IMAGE_ID=image_id, NETWORK=network.name, KINDS=",".join(network.kinds),
                         CREDIT="Contains modified Copernicus Sentinel data")
        file.write(kinds, 1)


def _outline(chance: np.ndarray, limit: float, photo: Photo) -> List[Tuple[Dict[str, Any], Tuple[float, float], float, float, int]]:
    """Outline, centre, area, length and score of each place where the chance is above the limit."""
    where = ndimage.binary_opening(chance >= limit, np.ones((2, 2)))        # single pixels are noise
    if not where.any():
        return []
    near = round(TOGETHER_M / photo.step_m)
    numbers, _ = ndimage.label(ndimage.uniform_filter(where.astype(np.float32), near + 1) > 1e-6, np.ones((3, 3)))
    numbers[~where] = 0
    km2 = (photo.step_m / 1000) ** 2
    area = np.bincount(numbers.ravel()) * km2
    corner = from_origin(photo.bounds[0], photo.bounds[3], photo.step_m, photo.step_m)
    found = []
    for number, box in enumerate(ndimage.find_objects(numbers), 1):
        if box is None or area[number] < SMALLEST_KM2:
            continue
        own = numbers[box] == number
        # A film of thousands of threads is drawn at 40 m, otherwise its outline has too many points.
        place = corner @ Affine.translation(box[1].start, box[0].start)
        rough = _halve(own)
        rough = rough if rough.any() else np.ones_like(rough)
        outline = {"type": "MultiPolygon", "coordinates": [
            shape["coordinates"] for shape, _ in shapes(rough.astype(np.uint8), mask=rough, connectivity=4,
                                                        transform=place @ Affine.scale(2))]}
        rows, columns = np.nonzero(own)
        found.append((outline, place @ (columns.mean() + 0.5, rows.mean() + 0.5), float(area[number]),
                      float(np.hypot(*own.shape)) * photo.step_m / 1000, round(float(chance[box][own].mean()))))
    return found


def _halve(own: np.ndarray) -> np.ndarray:
    full = np.pad(own, [(0, own.shape[0] % 2), (0, own.shape[1] % 2)])
    return full.reshape(full.shape[0] // 2, 2, full.shape[1] // 2, 2).sum(axis=(1, 3)) >= 2


def _on_the_map(photo: Photo, places: List[Tuple[Any, ...]]) -> List[PossibleSlick]:
    outlines = [transform_geom(CRS, "EPSG:4326", place[1], precision=5) for place in places]
    finds = []
    for number, (name, shape, centre, area_km2, length_km, score) in enumerate(places):
        (lon,), (lat,) = transform(CRS, "EPSG:4326", [centre[0]], [centre[1]])
        kind = likely_type("photo", PhotoView(photo.scene.captured_at, 1.0, {FINDS[name]: 1.0}))
        others = [other for index, other in enumerate(outlines) if index != number]
        finds.append(PossibleSlick(
            outline=outlines[number], centre_lat=round(lat, 5), centre_lon=round(lon, 5), area_km2=round(area_km2, 2),
            length_km=round(length_km, 1), contrast_db=None, wind_ms=None, score=score,
            picture=draw_photo(photo, outlines[number], others),
            likely_type=kind.type, type_confidence=kind.confidence, type_reasons=kind.reasons))
    return sorted(finds, key=lambda find: (-find.score, -find.area_km2))


def view(file: rasterio.DatasetReader, captured_at: datetime, inside: np.ndarray, window: Any) -> PhotoView:
    """What a stored map of kinds shows at a place: `inside` is True for its pixels in `window`."""
    kinds = file.read(1, window=window, boundless=True, fill_value=0)[inside]
    names = file.tags()["KINDS"].split(",")
    seen = kinds > 0
    count = np.bincount(kinds[seen], minlength=len(names) + 1)[1:] / max(1, int(seen.sum()))
    return PhotoView(captured_at, float(seen.mean()) if len(seen) else 0.0,
                     {NAMES[name]: float(share) for name, share in zip(names, count) if name in NAMES})
