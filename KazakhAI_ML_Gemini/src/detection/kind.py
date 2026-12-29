"""
The likely type of a find: oil, algae or muddy water, how sure that is, and why.

It puts together what the satellites saw at the same place within a day. Radar shows a smooth
place, but not which film makes it smooth. A colour photo shows the colour. The daily maps show
whether chlorophyll or mud is far above normal. If they do not agree, the type is unknown.
Only a person can confirm a type.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

OIL, ALGAE, MUD, UNKNOWN = "oil", "algae", "muddy_water", "unknown"
NAMES = {OIL: "oil", ALGAE: "algae", MUD: "muddy water"}

ENOUGH_SEEN = 0.3       # of the place of the find, to use a photo or a map at all
MOST = 0.5              # of what was seen there, to give the type
CLEAN = 0.8
AGREES = 0.2            # of a radar find must be oil for the trained network, then it agrees. See training/README.md

RADAR_ONLY = "Radar shows a dark, smooth place. Oil does that, but calm water and algae can too."
NETWORK_AGREES = "The trained network for radar images also takes it for oil."
NETWORK_DOUBTS = ("The trained network for radar images does not take it for oil. That rules nothing out: "
                  "it also doubted most of the real spill of August 2025.")
MUD_IS_ROUGH = "Mud does not make the sea smooth, so it does not explain the dark place."


@dataclass(frozen=True)
class PhotoView:
    """What the network says about the place of a find in one colour photo."""

    captured_at: datetime
    seen_share: float               # of the place, not under clouds
    shares: Dict[str, float]        # of what was seen: oil, algae, muddy_water and water


@dataclass(frozen=True)
class MapView:
    """What the daily map says about the place of a find."""

    captured_at: datetime
    seen_share: float
    shares: Dict[str, float]        # of what was seen: where algae or muddy_water are unusual
    chlorophyll: Optional[float]    # the middle value, mg/m3
    chlorophyll_times: Optional[float]      # compared with normal
    mud: Optional[float]            # g/m3
    mud_times: Optional[float]
    water_temp_c: Optional[float]


@dataclass(frozen=True)
class Kind:
    type: str
    confidence: Optional[str]       # high, medium, low, or None for an unknown type
    reasons: List[str] = field(default_factory=list)


def likely_type(source: str, photo: Optional[PhotoView] = None, colour_map: Optional[MapView] = None,
                network: Optional[bool] = None) -> Kind:
    """`source` is what found it: radar, photo or map. Photo and map are the closest in time, or None.
    `network` says for a find of radar whether the trained network takes it for oil too, or None without its opinion.
    It is a reason for the person who judges, and does not make the type surer: see training/README.md."""
    reasons = [RADAR_ONLY] if source == "radar" else []
    if network is not None:
        reasons.append(NETWORK_AGREES if network else NETWORK_DOUBTS)
    by_photo = _main(photo)
    by_map = _main(colour_map)
    if by_photo:
        reasons.append(f"The colour photo of {_when(photo)} shows {NAMES[by_photo]} on {photo.shares[by_photo]:.0%} of this place.")
    clean = photo is not None and photo.seen_share >= ENOUGH_SEEN and photo.shares.get("water", 0) >= CLEAN
    if clean and not by_photo:
        reasons.append(f"The colour photo of {_when(photo)} shows clean water here.")
    if colour_map and colour_map.seen_share >= ENOUGH_SEEN:
        reasons += _measured(colour_map, by_map)

    if (by_photo, by_map) == (MUD, ALGAE):
        reasons.append("Algae grow in muddy water too, so the photo and the map can both be right.")
        return Kind(ALGAE, "medium", reasons)
    if source == "radar" and MUD in (by_photo, by_map):
        # The north and the river mouths are always muddy. That must not hide a slick there.
        reasons.append(MUD_IS_ROUGH)
        return Kind(OIL, "high" if by_photo == OIL else "low", reasons)
    if by_photo and by_map and by_photo != by_map:
        reasons.append("The photo and the map do not agree, so the type is not clear.")
        return Kind(UNKNOWN, None, reasons)
    if by_photo:
        both = by_map == by_photo or (source == "radar" and by_photo == OIL)
        return Kind(by_photo, "high" if both else "medium", reasons)
    if by_map:
        return Kind(by_map, "low" if clean else "medium", reasons)
    if source == "radar":
        return Kind(OIL, "low", reasons)
    return Kind(UNKNOWN, None, reasons)


def _main(view: Optional[PhotoView | MapView]) -> Optional[str]:
    if view is None or view.seen_share < ENOUGH_SEEN:
        return None
    best = max(NAMES, key=lambda name: view.shares.get(name, 0))
    return best if view.shares.get(best, 0) >= MOST else None


def _measured(seen: MapView, unusual: Optional[str]) -> List[str]:
    month = f"{seen.captured_at:%B}"
    reasons = []
    for kind, what, value, times, unit in ((ALGAE, "Chlorophyll", seen.chlorophyll, seen.chlorophyll_times, "mg/m3"),
                                           (MUD, "Mud", seen.mud, seen.mud_times, "g/m3")):
        if value is None or times is None:
            continue
        if times >= 1.5:
            compared = f"{_number(times)} times higher than normal for {month}"
        elif times <= 0.67:
            compared = f"lower than normal for {month}"
        else:
            compared = f"normal for {month}"
        if unusual == kind or unusual is None:
            reasons.append(f"{what} here is {compared} ({_number(value)} {unit}).")
    if seen.water_temp_c is not None and unusual == ALGAE:
        reasons.append(f"The water is {seen.water_temp_c:.0f} °C.")
    return reasons


def _number(value: float) -> str:
    return f"{value:.0f}" if value >= 9.95 else f"{value:.1f}".removesuffix(".0")


def _when(photo: PhotoView) -> str:
    return f"{photo.captured_at.day} {photo.captured_at:%B, %H:%M} UTC"
