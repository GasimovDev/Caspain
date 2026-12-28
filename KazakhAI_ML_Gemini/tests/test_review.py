"""The rules of an answer: what a person says about a find, and the incidents that follow from it."""
import threading
from datetime import timedelta

import pytest

from src.review import ReviewError, review
from src.storage.db import Database
from test_checks_storage import HOUR, MINUTE, NOW, outcome, slick
from test_reviews_storage import found, numbers

def say(db, patch, answer="oil", who="reviewer-1", note=None, incident=None, at=NOW):
    return review(db, patch, who, answer, note, incident, at)

def refused(status, *args, **kwargs):
    with pytest.raises(ReviewError) as failure:
        say(*args, **kwargs)
    assert failure.value.status == status
    return str(failure.value)

def everything(db):
    """All incidents by ID: status and size."""
    rows = db._all("SELECT incident_id, status, size_km2 FROM incidents ORDER BY incident_id")
    return {row["incident_id"]: (row["status"], row["size_km2"]) for row in rows}

def test_oil_makes_an_incident_at_once(db):
    (patch,) = found(db, "A", slick(area_km2=17.2))
    answer = say(db, patch, note="  Dark line beside a platform\n", at=NOW + MINUTE)
    name = f"SLICK-20261228-{patch}"
    assert (answer["candidate"]["patch_id"], answer["candidate"]["state"]) == (patch, "oil")
    assert answer["candidate"]["incident_id"] == answer["incident"]["incident_id"] == name
    stored = db._one("SELECT * FROM incidents")
    known = {"incident_id": name, "status": "confirmed", "image_id": "A", "detected_at": NOW - 3 * HOUR,
             "confirmed_by": "reviewer-1", "confirmed_at": NOW + MINUTE, "size_km2": 17.2, "coordinates_lat": 42.05,
             "coordinates_lon": 51.05, "location_name": "42.05 N, 51.05 E", "pollution_type": "oil_hydrocarbon"}
    assert {key: value for key, value in stored.items() if value is not None} == known    # nothing is invented
    assert db.reviews_of(patch)[0]["note"] == "Dark line beside a platform"

@pytest.mark.parametrize("answer", ["not_oil", "unsure"])
def test_other_answers_make_no_incident(db, answer):
    (patch,) = found(db, "A", slick())
    result = say(db, patch, answer)
    assert result["candidate"]["state"] == answer and result["incident"] is None and everything(db) == {}

def test_pieces_of_one_slick_become_one_incident(db):
    small, large = found(db, "A", slick(90, area_km2=16.0), slick(80, area_km2=28.0))
    db._run("UPDATE patches SET centre_lat = 41.5, centre_lon = 50.9 WHERE patch_id = %s", (large,))
    name = say(db, small)["incident"]["incident_id"]
    joined = say(db, large, incident=name, who="reviewer-2", at=NOW + MINUTE)["incident"]
    assert joined["incident_id"] == name and joined["size_km2"] == 44.0
    assert (joined["coordinates_lat"], joined["location_name"]) == (41.5, "41.50 N, 50.90 E")    # of the largest
    assert (joined["confirmed_by"], joined["confirmed_at"]) == ("reviewer-2", NOW + MINUTE)
    assert everything(db) == {name: ("confirmed", 44.0)}

def test_not_oil_withdraws_and_oil_brings_back(db):
    (patch,) = found(db, "A", slick(area_km2=5.0))
    name = say(db, patch)["incident"]["incident_id"]
    assert say(db, patch, "not_oil", who="reviewer-2")["incident"] is None
    assert everything(db) == {name: ("withdrawn", 5.0)}
    assert say(db, patch, "unsure")["incident"] is None and everything(db)[name][0] == "withdrawn"
    assert say(db, patch)["incident"]["incident_id"] == name
    assert everything(db) == {name: ("confirmed", 5.0)} and len(db.reviews_of(patch)) == 4

def test_one_piece_less(db):
    a, b = found(db, "A", slick(90, area_km2=16.0), slick(80, area_km2=28.0))
    name = say(db, a)["incident"]["incident_id"]
    say(db, b, incident=name)
    say(db, a, "not_oil")                       # its first piece, which gave it the name
    assert everything(db) == {name: ("confirmed", 28.0)}
    say(db, a)                                  # goes back to where it was
    assert everything(db) == {name: ("confirmed", 44.0)}

def test_piece_moves_to_another_incident(db):
    a, b, c = found(db, "A", slick(90, area_km2=1.0), slick(80, area_km2=2.0), slick(70, area_km2=4.0))
    first, second = (say(db, patch)["incident"]["incident_id"] for patch in (a, b))
    say(db, c, incident=first)
    assert everything(db) == {first: ("confirmed", 5.0), second: ("confirmed", 2.0)}
    say(db, c, incident=second)
    assert everything(db) == {first: ("confirmed", 1.0), second: ("confirmed", 6.0)}
    say(db, a, incident=second)
    assert everything(db) == {first: ("withdrawn", 1.0), second: ("confirmed", 7.0)}
    own = f"SLICK-20261228-{c}"                 # a piece can also get an incident of its own
    assert say(db, c, incident=own)["incident"]["incident_id"] == own
    assert everything(db) == {first: ("withdrawn", 1.0), second: ("confirmed", 3.0), own: ("confirmed", 4.0)}

def test_same_answer_twice_changes_no_size(db):
    a, b = found(db, "A", slick(90, area_km2=16.0), slick(80, area_km2=28.0))
    name = say(db, a)["incident"]["incident_id"]
    for _ in range(2):
        say(db, a)
        say(db, b, incident=name)
    assert everything(db) == {name: ("confirmed", 44.0)}

def test_only_pieces_of_the_same_pass(db):
    (first,) = found(db, "A", slick())
    (near,) = found(db, "B", slick(), captured=NOW - 3 * HOUR + 10 * MINUTE)
    (far,) = found(db, "C", slick(), captured=NOW - 3 * HOUR - MINUTE)      # 11 minutes from the second one
    (later,) = found(db, "D", slick(), captured=NOW - HOUR)
    name = say(db, first)["incident"]["incident_id"]
    say(db, near, incident=name)
    assert "10 minutes" in refused(409, db, far, incident=name)
    say(db, near, "not_oil")
    say(db, far, incident=name)
    say(db, far, "not_oil")
    say(db, first, "not_oil")                   # also when nothing is left of it
    assert "same pass" in refused(409, db, later, incident=name)
    assert db.candidate(later)["state"] == "waiting" and db.reviews_of(later) == []

@pytest.mark.parametrize("status,change", [
    (404, {"incident": "SLICK-20261228-99"}), (404, {"incident": "x\x00"}), (404, {"incident": "\ud800"}),
    (422, {"answer": "not_oil", "incident": "SLICK-20261228-1"}), (422, {"answer": "perhaps"}),
    (422, {"note": "a" * 1001}), (422, {"note": "a\x00b"}), (422, {"note": "a\x1b[31mb"}), (422, {"note": "a\ud800"})])
def test_refused_answers_change_nothing(db, status, change):
    (patch,) = found(db, "A", slick())
    refused(status, db, patch, **change)
    assert db.reviews_of(patch) == [] and everything(db) == {}

def test_unknown_find(db):
    found(db, "A", slick())
    assert "looked through again" in refused(404, db, 99)

def test_note_with_line_breaks(db):
    (patch,) = found(db, "A", slick())
    note = "Первая строка\r\n" + "б" * 900
    say(db, patch, "unsure", note=note)
    say(db, patch, "unsure", note="  ")
    assert [row["note"] for row in db.reviews_of(patch)] == [None, note]

def test_two_people_answer_in_the_same_second(db, database_url):
    a, b = found(db, "A", slick(90, area_km2=16.0), slick(80, area_km2=28.0))
    others = [Database(database_url) for _ in range(6)]
    start, problems = threading.Barrier(6), []
    def answer(number, other):
        start.wait()
        try:
            say(other, a, who=f"reviewer-{number}")
        except Exception as exc:
            problems.append(exc)
    threads = [threading.Thread(target=answer, args=pair) for pair in enumerate(others)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    for other in others: other.close()
    assert problems == [] and len(db.reviews_of(a)) == 6
    assert everything(db) == {f"SLICK-20261228-{a}": ("confirmed", 16.0)}
    assert db.all_incidents()[0]["confirmed_by"] == db.reviews_of(a)[0]["reviewer"]      # the later answer counts

def test_image_checked_again_while_someone_answers(db, database_url):
    answered, open_find = found(db, "A", slick(90), slick(80))
    say(db, answered, "not_oil")
    db._run("UPDATE image_checks SET state = 'waiting', attempts = 0")
    other, problem = Database(database_url), []
    def answer():
        try:
            say(other, open_find)
        except ReviewError as exc:
            problem.append(exc.status)
    with db.transaction():
        db.check_done(db.claim_check(NOW), outcome(slick(50)), NOW)
        thread = threading.Thread(target=answer)
        thread.start()
        thread.join(timeout=0.5)
        assert thread.is_alive()                # it waits until the new result is stored
    thread.join(timeout=5)
    other.close()
    assert problem == [404] and everything(db) == {}
    assert [row["state"] for row in db.patches_of("A")] == ["not_oil", "waiting"]
    assert numbers(db.candidates("not_oil")) == [answered]
