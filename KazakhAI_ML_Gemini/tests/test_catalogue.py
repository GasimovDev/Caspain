import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from src.images import catalogue
from src.images.catalogue import SEARCH_URL, CatalogueError, Found, find_images, search_window

# Real answers of 28 December 2026 for 24 to 27 December with 4 images a page.
# Only the parts that nobody reads (assets, storage and login details) were cut out.
DATA = Path(__file__).parent / "data"
PAGES = [json.loads((DATA / f"catalogue_page_{n}.json").read_text()) for n in (1, 2)]
START, END = datetime(2026, 12, 24, tzinfo=timezone.utc), datetime(2026, 12, 27, tzinfo=timezone.utc)

class Answer:
    def __init__(self, body, status=200):
        self.status_code, self.body = status, body
    def json(self):
        if isinstance(self.body, str):
            raise requests.JSONDecodeError("not JSON", self.body, 0)
        return copy.deepcopy(self.body)

class Service:
    """Stands in for the catalogue: gives the prepared answers one after another."""
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []
    def post(self, url, json, timeout):
        self.asked.append((url, copy.deepcopy(json)))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

@pytest.fixture(autouse=True)
def waits(monkeypatch):
    seconds = []
    monkeypatch.setattr(catalogue.time, "sleep", seconds.append)
    return seconds

def next_link(page):
    return next(link for link in page["links"] if link["rel"] == "next")

def one_page(**changes):
    """The first page with only its third image, which lies over the watched area, changed."""
    page = {**copy.deepcopy(PAGES[0]), "links": []}
    page["features"] = page["features"][2:3]
    page["features"][0]["properties"].update(changes)
    return page

def test_both_pages_are_read():
    service = Service(*map(Answer, PAGES))
    images = find_images(START, END, service).images
    # Seven images touch the search box. Two of them show no watched sea.
    assert [i.image_id[49:-4] for i in images] == [
        "006070_00BC16_AD48", "006048_00BB48_6FD5", "006048_00BB48_C050", "006048_00BB48_16C1", "006048_00BB48_2A9D"]
    first, second = service.asked
    assert first[0] == second[0] == SEARCH_URL
    assert first[1]["collections"] == ["sentinel-1-grd"]
    assert first[1]["datetime"] == "2026-12-24T00:00:00Z/2026-12-27T00:00:00Z"
    assert second[1]["token"] == next_link(PAGES[0])["body"]["token"]

def test_what_is_known_about_an_image():
    image = find_images(START, END, Service(Answer(one_page()))).images[0]
    real = PAGES[0]["features"][2]
    assert image.image_id == real["id"]
    assert image.platform == "sentinel-1d"
    assert image.captured_at.isoformat().startswith(real["properties"]["start_datetime"][:19])
    assert image.captured_at < image.capture_ended_at < image.published_at
    assert image.captured_at.utcoffset() == timedelta(0)
    assert image.orbit_direction == real["properties"]["sat:orbit_state"]
    assert image.relative_orbit == real["properties"]["sat:relative_orbit"]
    assert image.footprint == real["geometry"]
    assert image.sea_area_km2 > 25

@pytest.mark.parametrize("href", ["https://example.com/v1/search", "http://stac.dataspace.copernicus.eu/v1/search"])
def test_next_page_on_another_host_is_refused(href):
    page = copy.deepcopy(PAGES[0])
    next_link(page)["href"] = href
    service = Service(Answer(page))
    with pytest.raises(CatalogueError, match="next page"):
        find_images(START, END, service)
    assert len(service.asked) == 1

def test_endless_paging_stops():
    page = {**PAGES[0], "features": []}
    with pytest.raises(CatalogueError, match="pages"):
        find_images(START, END, Service(*[Answer(page)] * 200))

def test_other_places_and_modes_are_left_out():
    away = one_page()
    away["features"][0]["geometry"] = {"type": "Polygon", "coordinates": [
        [[34, 42], [36, 42], [36, 44], [34, 44], [34, 42]]]}
    assert find_images(START, END, Service(Answer(away))) == Found([], 0)
    assert find_images(START, END, Service(Answer(one_page(**{"sar:instrument_mode": "EW"})))) == Found([], 0)
    assert find_images(START, END, Service(Answer(one_page(**{"sar:polarizations": ["VV"]})))) == Found([], 0)

def test_one_unreadable_entry_does_not_hide_the_others(caplog):
    page = {**copy.deepcopy(PAGES[0]), "links": []}
    whole = {i.image_id for i in find_images(START, END, Service(Answer(page))).images}
    broken = page["features"][2]
    del broken["properties"]["start_datetime"]
    assert {i.image_id for i in find_images(START, END, Service(Answer(page))).images} == whole - {broken["id"]}
    assert broken["id"] in caplog.text
    assert find_images(START, END, Service(Answer(page))).unreadable == 1

def test_name_that_is_not_a_product_name_is_refused(caplog):
    page = {**copy.deepcopy(PAGES[0]), "links": []}
    page["features"][0]["id"] = "../../etc/passwd"
    found = find_images(START, END, Service(Answer(page)))
    assert found.unreadable == 1 and not any("passwd" in i.image_id for i in found.images)

def test_changed_catalogue_is_an_error_and_not_an_empty_answer():
    page = {**copy.deepcopy(PAGES[0]), "links": []}
    for entry in page["features"]:
        entry["properties"]["start_time"] = entry["properties"].pop("start_datetime")
    with pytest.raises(CatalogueError, match="may have changed: 3 entries could not be read"):
        find_images(START, END, Service(Answer(page)))

def test_short_outage_is_survived(waits):
    service = Service(Answer({}, 503), requests.ConnectionError("reset"), Answer(one_page()))
    assert len(find_images(START, END, service).images) == 1
    assert waits == [1, 2]

@pytest.mark.parametrize("answer", [Answer({}, 503), Answer("<html>"), requests.ConnectionError("reset")])
def test_long_outage_is_an_error(answer):
    service = Service(*[answer] * 9)
    with pytest.raises(CatalogueError):
        find_images(START, END, service)
    assert len(service.asked) == 3

def test_refused_request_is_not_repeated():
    service = Service(Answer({}, 400))
    with pytest.raises(CatalogueError, match="400"):
        find_images(START, END, service)
    assert len(service.asked) == 1

def test_same_image_is_stored_once(db):
    images = find_images(START, END, Service(Answer(one_page()))).images
    assert db.add_images(images) == 1
    assert db.add_images(images) == 0
    assert db.add_images([]) == 0
    row = db.image(images[0].image_id)
    assert row["status"] == "waiting" and row["attempts"] == 0
    assert row["captured_at"] == images[0].captured_at and row["footprint"] == images[0].footprint

def test_nothing_is_missed_after_a_break():
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    assert search_window(None, now) == (now - timedelta(hours=48), now)
    assert search_window(now - timedelta(minutes=30), now) == (now - timedelta(days=3, minutes=30), now)
    assert search_window(now - timedelta(days=20), now) == (now - timedelta(days=23), now)
