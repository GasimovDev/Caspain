"""
Makes the pictures and the table with which two people check our outlines of the Caspian windows.

    python caspian/make_pictures.py <windows folder> <result folder>

writes caspian-pictures.pdf, with one numbered page for each window (plain on the left, with the
outline on the right), and caspian-answers.xlsx, with one line for each page. The windows are in
random order and the list they belong to is not shown.
"""

from __future__ import annotations

import csv
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

import matplotlib
import numpy as np
import rasterio
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "KazakhAI_ML_Gemini"))
from src.detection.conditions import ConditionsError, conditions_at  # noqa: E402

PLACES = {"aktau": "Off Aktau", "baku-bay": "Bay of Baku", "bautino": "Off Bautino", "cheleken": "Off Cheleken", "chilov": "Chilov island",
          "guneshli": "Guneshli platforms", "kalamkas": "Off Kalamkas", "kashagan": "Kashagan", "kura-mouth": "Mouth of the Kura",
          "north-open": "Open sea in the north", "oil-rocks": "Oil Rocks", "route-north": "Kuryk to Baku route, north",
          "route-south": "Kuryk to Baku route, south", "sefid-rud": "Mouth of the Sefid Rud", "ural-mouth": "Mouth of the Ural",
          "volga-east": "East of the Volga"}
SHOWS = {"clean": "mostly clean water", "film": "oil film (red)", "mud": "muddy water (orange)",
         "cloud": "clouds, haze or ice (white)", "unclear": "I can't tell"}
HOW = ("Each person fills in an own copy, without talking to the other one first. It takes one to two hours.",
       "Open caspian-pictures.pdf. On each page the same square of sea is shown twice: plain, and with the outlines.",
       "For each page choose right, wrong or can't tell in the sheet Answers. \"Can't tell\" is a good answer.",
       "Right means: the main thing in the picture has the correct name, and its outline is roughly in the correct place.",
       "An outline that is a little too large or too small is still right.",
       "Each picture is brightened by itself, so the same water can look green, blue or pink on two pages.",
       "Oil looks like bright or dark threads and smooth patches with sharp edges, often starting at a platform.",
       "Muddy water looks like soft clouds in the water, near a shore or a river mouth.",
       "Straight lines across the whole picture come from the camera and mean nothing.")
OUTLINES = {1: (255, 40, 40), 2: (60, 230, 60), 3: (255, 150, 30), 4: (255, 90, 255), 5: (255, 230, 0), 6: (255, 255, 255)}
SMALLEST = 12               # pixels. Smaller outlines only make the picture restless
SIDE, GAP, HEAD = 700, 20, 120
BAKU = timezone(timedelta(hours=4))


def colours_of(bands: np.ndarray) -> np.ndarray:
    """Red, green and blue as the eye sees them, but with more contrast."""
    light = bands[[3, 2, 1]].astype(np.float32)
    known = np.isfinite(light).all(axis=0)
    low, high = np.percentile(light[:, known], [0.5, 98.5], axis=1)
    stretched = (np.nan_to_num(light) - low[:, None, None]) / np.maximum(high - low, 0.02)[:, None, None]
    return (np.clip(stretched, 0, 1) ** 0.8 * 255 * known).astype(np.uint8).transpose(1, 2, 0)


def outlined(plain: np.ndarray, kinds: np.ndarray) -> np.ndarray:
    result = plain.copy()
    for kind, colour in OUTLINES.items():
        numbers, _ = ndimage.label(ndimage.binary_closing(kinds == kind, iterations=2), np.ones((3, 3)))
        inside = (np.bincount(numbers.ravel()) >= SMALLEST)[numbers] & (numbers > 0)
        result[ndimage.binary_dilation(inside, iterations=2) & ~inside] = colour
    return result


def page(number: int, row: Dict[str, str], label: Dict[str, str], folder: Path) -> Image.Image:
    with np.load(folder / f"{row['window']}.npz") as stored:
        plain = colours_of(stored["bands"])
    with rasterio.open(HERE / "masks" / f"{row['window']}.png") as file:
        kinds = file.read(1)
    sheet = Image.new("RGB", (2 * SIDE + 3 * GAP, SIDE + HEAD + GAP), "white")
    for left, picture in ((GAP, plain), (2 * GAP + SIDE, outlined(plain, kinds))):
        sheet.paste(Image.fromarray(picture), (left, HEAD))
    large, small = (ImageFont.truetype(str(Path(matplotlib.get_data_path()) / "fonts" / "ttf" / name), size)
                    for name, size in (("DejaVuSans-Bold.ttf", 30), ("DejaVuSans.ttf", 19)))
    pen = ImageDraw.Draw(sheet)
    taken = datetime.strptime(row["photo"].split("_")[2], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
    try:
        left, top, width = float(row["left"]), float(row["top"]), SIDE * 20
        wind = f"wind {conditions_at(taken).on_grid((left, top - width, left + width, top), 2000)[0].mean():.0f} m/s, "
    except ConditionsError:
        wind = ""
    title = f"{number}   {PLACES[row['place']]}, {taken.day} {taken:%B %Y}"
    pen.text((GAP, 14), title, "black", large.font_variant(size=min(30, int(30 * SIDE / large.getlength(title)))))
    pen.text((GAP, 58), f"{taken.astimezone(BAKU):%H:%M} in Baku, {wind}sun {90 - float(row['sun_zenith']):.0f}\N{DEGREE SIGN} above the horizon.",
             (90, 90, 90), small)
    pen.text((GAP, 84), "The square is 14 km wide.", (90, 90, 90), small)
    pen.text((2 * GAP + SIDE, 14), f"Claude's answer: {SHOWS[label['shows']]}", "black", ImageFont.truetype(large.path, 24))
    pen.text((2 * GAP + SIDE, 58), "Outlines: red oil, green algae, orange mud, white clouds or ice,", (90, 90, 90), small)
    pen.text((2 * GAP + SIDE, 84), "yellow platforms, ships and land, pink floating things", (90, 90, 90), small)
    return sheet


def table(rows: List[Dict[str, str]], labels: Dict[str, Dict[str, str]], target: Path) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "Answers"
    sheet.append(["Page", "Claude's answer", "Your answer", "If wrong: what is it?", "Note"])
    for number, row in enumerate(rows, 1):
        sheet.append([number, SHOWS[labels[row["window"]]["shows"]]])
    for cell in sheet[1]:
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E79")
        cell.alignment = Alignment(vertical="center")
    for column, width in zip("ABCDE", (8, 34, 16, 24, 50)):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"
    for column, choices in (("C", "right,wrong,can't tell"), ("D", "clean water,oil,algae,mud,clouds or ice,something else")):
        rule = DataValidation(type="list", formula1=f'"{choices}"', allow_blank=True, showErrorMessage=True,
                              error="Please choose one of the list.")
        sheet.add_data_validation(rule)
        rule.add(f"{column}2:{column}{len(rows) + 1}")
    help_page = book.create_sheet("How to check")
    for line in HOW:
        help_page.append([line])
    help_page.column_dimensions["A"].width = 120
    book.save(target)


def main(folder: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    with (HERE / "windows.csv").open(encoding="utf-8") as file:
        rows = sorted(csv.DictReader(file), key=lambda row: row["window"])
    with (HERE / "labels.csv").open(encoding="utf-8") as file:
        labels = {row["window"]: row for row in csv.DictReader(file)}
    random.Random(2026).shuffle(rows)
    pages = [page(number, row, labels[row["window"]], folder) for number, row in enumerate(rows, 1)]
    pages[0].save(target / "caspian-pictures.pdf", save_all=True, append_images=pages[1:], quality=85, resolution=130)
    table(rows, labels, target / "caspian-answers.xlsx")
    with (HERE / "pages.csv").open("w", newline="", encoding="utf-8") as file:     # to read the answers back
        writer = csv.writer(file)
        writer.writerow(["page", "window"])
        writer.writerows(enumerate((row["window"] for row in rows), 1))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
