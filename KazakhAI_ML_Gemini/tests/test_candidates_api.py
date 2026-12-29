"""The finds that people judge, through the API."""
from datetime import datetime, timedelta, timezone

import pytest

from src.detection.check import PossibleSlick
from test_images_api import OUTLINE, result
from tests_support import PNG, store_image

ANNA, BORIS = "anna-key-0123456789-abc", "boris-key-0123456789-xyz"
NOW = datetime.now(timezone.utc).replace(microsecond=0)
PASS = NOW - timedelta(hours=5)

def with_slicks(db, name, captured, *places):
    """An image with a possible slick at each place: latitude, longitude, km², score."""
    store_image(db, name, captured, NOW)
    found = result("possible_slicks")
    found.patches.extend(PossibleSlick(outline=OUTLINE, centre_lat=lat, centre_lon=lon, area_km2=area, length_km=26.0,
                                       contrast_db=3.5, wind_ms=4.5, score=score, picture=PNG + name.encode())
                         for lat, lon, area, score in places)
    db.check_done(db.claim_check(NOW), found, NOW)
    return [row["patch_id"] for row in db.patches_of(name)]

@pytest.fixture
def finds(client, db, monkeypatch):
    """Two images of one pass with three finds, and an older image with one."""
    monkeypatch.setenv("REVIEWER_KEYS", f"anna:{ANNA},boris:{BORIS}")
    a, b = with_slicks(db, "NORTH", PASS, (42.0, 51.0, 28.0, 90), (41.0, 51.0, 3.0, 50))
    c, = with_slicks(db, "SOUTH", PASS - timedelta(seconds=25), (41.7, 51.1, 16.0, 70))
    d, = with_slicks(db, "OLD", PASS - timedelta(days=9), (42.0, 51.0, 5.0, 99))
    client.finds = a, b, c, d
    return client

def say(client, patch, answer, key=ANNA, **more):
    return client.post(f"/api/v1/candidates/{patch}/review", json={"answer": answer, **more},
                       headers={"X-API-Key": key} if key else {})

def listed(client, query=""):
    body = client.get(f"/api/v1/candidates{query}")
    assert body.status_code == 200, body.text
    body = body.json()
    assert (body["status"], body["data_type"], body["count"]) == ("success", "candidates", len(body["candidates"]))
    return [find["patch_id"] for find in body["candidates"]]

def test_finds_that_wait(finds):
    a, b, c, d = finds.finds
    assert listed(finds) == [a, b, c, d]                 # the newest image first, then the highest score
    first = finds.get("/api/v1/candidates").json()["candidates"][0]
    assert datetime.fromisoformat(first.pop("captured_at")) == PASS
    assert first == {"patch_id": a, "image_id": "NORTH", "platform": "sentinel-1a", "detector_tested": True, "centre_lat": 42.0,
                     "centre_lon": 51.0, "area_km2": 28.0, "length_km": 26.0, "contrast_db": 3.5, "wind_ms": 4.5,
                     "score": 90, "state": "waiting", "incident_id": None, "source": "radar", "likely_type": "unknown",
                     "type_confidence": None, "type_reasons": [], "network_agrees": None}

def test_no_finds_yet(client):
    assert listed(client) == []

def test_filters(finds):
    a, b, c, d = finds.finds
    say(finds, a, "oil"), say(finds, b, "not_oil"), say(finds, c, "unsure")
    for state, expected in (("waiting", [d]), ("oil", [a]), ("not_oil", [b]), ("unsure", [c]), ("all", [a, b, c, d])):
        assert listed(finds, f"?state={state}") == expected
    day = (PASS - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert listed(finds, f"?state=all&from={day}") == [a, b, c] and listed(finds, f"?state=all&to={day}") == [d]
    assert listed(finds, "?state=all&limit=2") == [a, b]

@pytest.mark.parametrize("query", ["state=clean", "state=", "limit=0", "limit=1001", "from=yesterday"])
def test_wrong_filter_is_refused(client, query):
    assert client.get(f"/api/v1/candidates?{query}").status_code == 422

def test_one_find_and_those_beside_it(finds):
    a, b, c, d = finds.finds
    body = finds.get(f"/api/v1/candidates/{a}").json()
    assert body["status"] == "success" and body["candidate"]["outline"] == OUTLINE
    listed_find = finds.get("/api/v1/candidates").json()["candidates"][0]
    assert {key: value for key, value in body["candidate"].items() if key != "outline"} == listed_find
    (near,) = body["nearby"]                             # b is 111 km away, d is from another day
    assert near["patch_id"] == c and near["state"] == "waiting" and near["distance_km"] == pytest.approx(34.4, abs=0.2)
    assert [find["patch_id"] for find in finds.get(f"/api/v1/candidates/{d}").json()["nearby"]] == []

def test_picture(finds):
    answer = finds.get(f"/api/v1/candidates/{finds.finds[0]}/image")
    assert answer.status_code == 200 and answer.content == PNG + b"NORTH"
    assert answer.headers["content-type"] == "image/png"
    assert answer.headers["cache-control"] == "public, max-age=31536000, immutable"

@pytest.mark.parametrize("path", ["", "/image", "/reviews"])
@pytest.mark.parametrize("number,status", [("999", 404), ("0", 422), ("-1", 422), ("one", 422), (str(2**63), 422),
                                           (str(2**63 - 1), 404)])
def test_unknown_find(finds, path, number, status):
    answer = finds.get(f"/api/v1/candidates/{number}{path}", headers={"X-API-Key": ANNA})
    assert answer.status_code == status
    if status == 404:
        assert "looked through again" in answer.json()["detail"]

def test_find_that_was_replaced_cannot_be_answered(finds, db):
    a, *_ = finds.finds
    db._run("UPDATE image_checks SET state = 'waiting', attempts = 0 WHERE image_id = 'NORTH'")
    db.check_done(db.claim_check(NOW), result("possible_slicks", (50,)), NOW)
    answer = say(finds, a, "oil")
    assert answer.status_code == 404 and "looked through again" in answer.json()["detail"]
    assert db.all_incidents() == []

def test_an_answer_shows_everywhere_at_once(finds):
    a, b, c, d = finds.finds
    before = datetime.now(timezone.utc)
    answer = say(finds, a, "oil", note="Beside a ship")
    assert answer.status_code == 200 and answer.json()["status"] == "success"
    name = f"SLICK-{PASS:%Y%m%d}-{a}"
    incident = answer.json()["incident"]
    assert (incident["incident_id"], incident["status"], incident["image_id"], incident["confirmed_by"]) == (
        name, "active", "NORTH", "anna")
    assert before <= datetime.fromisoformat(incident["confirmed_at"]) <= datetime.now(timezone.utc)
    assert answer.json()["candidate"] == finds.get(f"/api/v1/candidates/{a}").json()["candidate"]
    assert finds.get("/api/v1/incidents").json()["incidents"] == [incident]
    assert finds.get(f"/api/v1/incidents/{name}").json()["incident"] == incident
    assert [(p["state"], p["incident_id"]) for p in finds.get("/api/v1/images/NORTH").json()["possible_slicks"]] == [
        ("oil", name), ("waiting", None)]
    assert listed(finds) == [b, c, d] and listed(finds, "?state=oil") == [a]
    stats = finds.get("/api/v1/stats").json()["stats"]
    assert (stats["incidents"], stats["candidates_oil"], stats["candidates_waiting"]) == (1, 1, 3)

def test_pieces_are_joined_and_corrected(finds):
    a, _, c, d = finds.finds
    name = say(finds, a, "oil").json()["incident"]["incident_id"]
    assert say(finds, c, "oil", key=BORIS, incident_id=name).json()["incident"]["size_km2"] == 44.0
    refused = say(finds, d, "oil", incident_id=name)
    assert refused.status_code == 409 and "10 minutes" in refused.json()["detail"]
    say(finds, a, "not_oil"), say(finds, c, "not_oil")
    assert finds.get("/api/v1/incidents").json()["incidents"] == []
    assert finds.get(f"/api/v1/incidents/{name}").json()["incident"]["status"] == "withdrawn"

@pytest.mark.parametrize("key,status", [(None, 401), ("wrong", 401), ("test-admin-key", 401)])
def test_without_a_key_nothing_is_stored(finds, db, key, status):
    a, *_ = finds.finds
    assert say(finds, a, "oil", key=key).status_code == status
    headers = {"X-API-Key": key} if key else {}
    assert finds.get(f"/api/v1/candidates/{a}/reviews", headers=headers).status_code == status
    assert db.reviews_of(a) == [] and db.all_incidents() == []

def test_closed_while_no_reviewer_is_set_up(finds, db, monkeypatch):
    a, *_ = finds.finds
    monkeypatch.setenv("REVIEWER_KEYS", f"anna:{ANNA},")
    assert say(finds, a, "oil").status_code == 503 and db.reviews_of(a) == []
    assert finds.get("/api/v1/health").json()["reviewing"]["status"] == "not_set_up"
    assert listed(finds) != [] and finds.get(f"/api/v1/candidates/{a}/image").status_code == 200

@pytest.mark.parametrize("body", [
    {}, {"answer": "yes"}, {"answer": "oil", "note": "a" * 1001}, {"answer": "oil", "note": "a\x00"},
    {"answer": "not_oil", "incident_id": "SLICK-20261228-1"}, {"answer": "oil", "incidentid": "SLICK-20261228-1"}])
def test_wrong_answer_is_refused(finds, db, body):
    a, *_ = finds.finds
    assert finds.post(f"/api/v1/candidates/{a}/review", json=body, headers={"X-API-Key": ANNA}).status_code == 422
    assert db.reviews_of(a) == []

@pytest.mark.parametrize("field", ["note", "incident_id"])
def test_half_a_character_is_refused(finds, field):
    text = '{"answer": "oil", "%s": "\\ud800"}' % field
    answer = finds.post(f"/api/v1/candidates/{finds.finds[0]}/review", content=text,
                        headers={"X-API-Key": ANNA, "Content-Type": "application/json"})
    assert answer.status_code == (404 if field == "incident_id" else 422)

def test_history_needs_a_key_and_shows_every_answer(finds):
    a, *_ = finds.finds
    say(finds, a, "unsure", note="Вижу судно\nи полосу")
    say(finds, a, "not_oil", key=BORIS)
    body = finds.get(f"/api/v1/candidates/{a}/reviews", headers={"X-API-Key": BORIS}).json()
    assert (body["status"], body["count"]) == ("success", 2)
    assert [(r["reviewer"], r["answer"], r["note"], r["incident_id"]) for r in body["reviews"]] == [
        ("boris", "not_oil", None, None), ("anna", "unsure", "Вижу судно\nи полосу", None)]
    assert set(body["reviews"][0]) == {"review_id", "reviewer", "answer", "note", "incident_id", "reviewed_at"}
    open_pages = "".join(finds.get(f"/api/v1/{page}").text for page in
                         ("candidates?state=all", f"candidates/{a}", "images/NORTH", "stats", "health", "incidents"))
    assert "судно" not in open_pages and "boris" not in open_pages

def test_health_says_how_reviewing_goes(finds):
    reviewing = finds.get("/api/v1/health").json()["reviewing"]
    assert datetime.fromisoformat(reviewing.pop("oldest_waiting_at")) == NOW
    assert reviewing == {"status": "ready", "waiting": 4}

def test_docs_ask_for_the_key(client):
    paths = client.get("/openapi.json").json()
    assert paths["components"]["securitySchemes"]["Reviewer key"]["name"] == "X-API-Key"
    assert paths["paths"]["/api/v1/candidates/{patch_id}/review"]["post"]["security"] == [{"Reviewer key": []}]
    assert "security" not in paths["paths"]["/api/v1/candidates"]["get"]
    (example,) = paths["components"]["schemas"]["ReviewRequest"]["examples"]     # what /docs fills in
    assert set(example) == {"answer", "note"}

def test_start_says_why_nobody_can_answer(client, monkeypatch, caplog, database_url):
    import api.app as app_module
    from fastapi.testclient import TestClient
    monkeypatch.setattr(app_module, "_db", None)
    monkeypatch.setenv("REVIEWER_KEYS", ANNA)
    with TestClient(app_module.app):
        pass
    assert "REVIEWER_KEYS cannot be used. Part 1 is not written as name:key." in caplog.text and ANNA not in caplog.text
