import csv
from collections import defaultdict
from pathlib import Path

CASPIAN = Path(__file__).resolve().parents[1] / "caspian"


def rows(name):
    with (CASPIAN / name).open(encoding="utf-8") as file:
        return list(csv.DictReader(file))


def test_only_oil_rocks_is_in_both_lists_and_there_on_other_days():
    """The network must be tested on places it never saw. Films on photos were only found at Oil Rocks, so there it is other days."""
    lists = defaultdict(lambda: defaultdict(set))
    for row in rows("labels.csv"):
        place, day = row["window"].rsplit("_", 1)
        lists[place][row["list"]].add(day)
    assert {place for place, of in lists.items() if len(of) > 1} == {"oil-rocks"}
    assert not lists["oil-rocks"]["learn"] & lists["oil-rocks"]["exam"]


def test_ordinary_photos_are_not_from_the_sea_where_films_are_common():
    photos = {row["photo"] for row in rows("ordinary.csv")}
    assert len(photos) >= 40 and not any(tile in photo for photo in photos for tile in ("T39TVE", "T39TVF", "T39TUE", "T39TUF"))
    assert not photos & {row["photo"] for row in rows("windows.csv")}
