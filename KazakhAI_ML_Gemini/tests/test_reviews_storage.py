"""Pictures, answers and incidents in the database."""
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

import src.storage.db as db_module
from src.storage.db import Database
from test_checks_storage import HOUR, NOW, OUTLINE, outcome, slick
from tests_support import PNG, store_image

def found(db, name, *slicks, captured=NOW - 3 * HOUR):
    """An image with these possible slicks. Returns their numbers, the highest score first."""
    store_image(db, name, captured, NOW)
    db.check_done(db.claim_check(NOW), outcome(*slicks), NOW)
    return [patch["patch_id"] for patch in db.patches_of(name)]

def answer(db, patch, answer, who="reviewer-1", incident=None, note=None):
    db.add_review(patch, who, answer, note, incident, NOW)

def incident(db, name="SLICK-1", image="A", **other):
    db.upsert_incident({"incident_id": name, "status": "confirmed", "image_id": image, "confirmed_by": "reviewer-1",
                        "confirmed_at": NOW, "detected_at": datetime.now(timezone.utc) - HOUR, **other})

def confirm(db, patch, name="SLICK-1", image="A", **other):
    with db.transaction():
        incident(db, name, image, **other)
        answer(db, patch, "oil", incident=name)

def numbers(rows):
    return [row["patch_id"] for row in rows]

def test_picture_is_kept_with_its_patch(db):
    first, second = found(db, "A", slick(90), slick(40))
    assert db.picture_of(first) == PNG and db.picture_of(second) == PNG and db.picture_of(99) is None

def test_patch_and_picture_are_kept_together_or_not_at_all(db):
    store_image(db, "A", NOW - 3 * HOUR, NOW)
    broken = slick()
    object.__setattr__(broken, "picture", None)
    with pytest.raises(psycopg.errors.NotNullViolation):
        db.check_done(db.claim_check(NOW), outcome(broken), NOW)
    assert db.patches_of("A") == [] and db.count_checks() == {"checking": 1}

def test_finds_from_before_this_version_get_their_picture(database_url, monkeypatch, tmp_path):
    for file in ("001_start.sql", "002_checks.sql"):
        (tmp_path / file).write_text((db_module.MIGRATIONS / file).read_text())
    db = Database(database_url)
    with monkeypatch.context() as old:
        old.setattr(db_module, "MIGRATIONS", tmp_path)
        db.migrate()
    with db.transaction() as conn:
        for name, result in (("WITH", "possible_slicks"), ("WITHOUT", "nothing_found")):
            conn.execute("INSERT INTO images (image_id, platform, captured_at, capture_ended_at, footprint, sea_area_km2, "
                         "status, file_key, file_sha256, stored_at) VALUES (%s, 'x', now(), now(), '{}', 1, 'stored', "
                         "'k', 'c', now())", (name,))
            conn.execute("INSERT INTO image_checks (image_id, state, result, detector, checked_at) "
                         "VALUES (%s, 'done', %s, 'x', now())", (name, result))
        conn.execute("INSERT INTO patches (image_id, outline, centre_lat, centre_lon, area_km2, length_km, contrast_db, "
                     "wind_ms, score) VALUES ('WITH', '{}', 1, 1, 1, 1, 1, 1, 1)")
    assert db.migrate() == ["003_reviews.sql", "004_satellites.sql", "005_types.sql", "006_forecast.sql"]
    assert db.candidates() == []                 # nobody can judge it yet
    db.recover_stuck(NOW)
    assert db.count_checks() == {"done": 1, "waiting": 1}
    image = db.claim_check(NOW)
    assert image["image_id"] == "WITH" and image["check_attempts"] == 1
    db.check_done(image, outcome(slick()), NOW)
    db.recover_stuck(NOW)
    assert db.count_checks() == {"done": 2} and len(db.candidates()) == 1
    db.close()

def test_answered_find_survives_another_check(db):
    first, second = found(db, "A", slick(90), slick(40))
    answer(db, first, "not_oil")
    db._run("UPDATE image_checks SET state = 'waiting', attempts = 0")
    db.check_done(db.claim_check(NOW), outcome(slick(55)), NOW)
    kept, new = db.patches_of("A")
    assert kept["patch_id"] == first and new["patch_id"] not in (first, second) and db.picture_of(first) == PNG
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        db._run("DELETE FROM patches")
    db._run("DELETE FROM patch_pictures WHERE patch_id = %s", (first,))
    db.recover_stuck(NOW)
    assert db.count_checks() == {"done": 1}      # a new check would not give it another picture

def test_latest_answer_counts(db):
    (patch,) = found(db, "A", slick())
    def state():
        row = db.candidate(patch)
        assert (row["state"], row["incident_id"]) == tuple(db.patches_of("A")[0][k] for k in ("state", "incident_id"))
        return row["state"], row["incident_id"]
    assert state() == ("waiting", None)
    answer(db, patch, "unsure", note="Could be algae")
    assert state() == ("unsure", None)
    confirm(db, patch)
    assert state() == ("oil", "SLICK-1")
    answer(db, patch, "not_oil", who="reviewer-2")
    assert state() == ("not_oil", None)
    rows = db.reviews_of(patch)
    assert [(r["reviewer"], r["answer"], r["note"], r["incident_id"]) for r in rows] == [
        ("reviewer-2", "not_oil", None, None), ("reviewer-1", "oil", None, "SLICK-1"),
        ("reviewer-1", "unsure", "Could be algae", None)]
    assert all(r["reviewed_at"] == NOW for r in rows)

@pytest.mark.parametrize("given,name", [("oil", None), ("not_oil", "SLICK-1"), ("perhaps", None)])
def test_database_refuses_an_impossible_answer(db, given, name):
    (patch,) = found(db, "A", slick())
    incident(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        answer(db, patch, given, incident=name)

def test_incident_without_a_person_is_refused(db):
    found(db, "A", slick())
    for missing in ("confirmed_by", "confirmed_at", "image_id"):
        with pytest.raises(psycopg.errors.NotNullViolation):
            incident(db, **{missing: None}) if missing != "image_id" else incident(db, image=None)
    with pytest.raises(psycopg.errors.CheckViolation):
        incident(db, status="active")
    assert db.all_incidents() == []

def test_newest_image_first_then_the_highest_score(db):
    old = found(db, "OLD", slick(99), captured=NOW - 30 * HOUR)
    new = found(db, "NEW", slick(90), slick(40))
    assert numbers(db.candidates()) == new + old
    assert numbers(db.candidates(limit=1)) == new[:1]
    assert numbers(db.candidates(end=NOW - 24 * HOUR)) == old and numbers(db.candidates(start=NOW - 24 * HOUR)) == new
    row = db.candidates()[0]
    assert (row["image_id"], row["captured_at"], row["platform"], row["score"]) == ("NEW", NOW - 3 * HOUR, "sentinel-1a", 90)
    assert "outline" not in row and db.candidate(row["patch_id"])["outline"] == OUTLINE
    assert db.candidate(99) is None

def test_candidates_by_state(db):
    a, b, c, d = found(db, "A", slick(4), slick(3), slick(2), slick(1))
    confirm(db, a)
    answer(db, b, "not_oil")
    answer(db, c, "unsure")
    assert [numbers(db.candidates(state)) for state in ("oil", "not_oil", "unsure", "waiting")] == [[a], [b], [c], [d]]
    assert numbers(db.candidates("all")) == [a, b, c, d] and numbers(db.candidates()) == [d]

def test_finds_of_the_same_pass(db):
    (a,) = found(db, "A", slick())
    (b,) = found(db, "B", slick(), captured=NOW - 3 * HOUR + timedelta(minutes=10))
    found(db, "C", slick(), captured=NOW - 3 * HOUR - timedelta(minutes=11))
    assert numbers(db.candidates_of_pass(NOW - 3 * HOUR, "sentinel-1a")) == [b, a]

def test_age_of_an_incident(db):
    patches = found(db, "A", slick(3), slick(2), slick(1))
    now = datetime.now(timezone.utc)
    for patch, name, hours in zip(patches, ("YOUNG", "OLD", "WRONG"), (71, 73, 1)):
        confirm(db, patch, name, detected_at=now - hours * HOUR, status="withdrawn" if name == "WRONG" else "confirmed")
    assert {i["incident_id"]: i["status"] for i in db.all_incidents()} == {"YOUNG": "active", "OLD": "past"}
    assert [(i["incident_id"], i["status"]) for i in db.all_incidents(withdrawn=True)] == [("WRONG", "withdrawn")]
    assert db.incident_by_id("WRONG")["status"] == "withdrawn" and db.incident_by_id("OLD")["status"] == "past"
    assert db.stats()["incidents"] == 2 and db.stats()["incidents_by_type"] == {None: 2}

def test_pieces_of_an_incident(db):
    small, large, moved = found(db, "A", slick(9, area_km2=2), slick(8, area_km2=20), slick(7, area_km2=30))
    for patch in (small, large, moved):
        confirm(db, patch)
    confirm(db, moved, "SLICK-2")
    pieces = db.patches_of_incident("SLICK-1")
    assert numbers(pieces) == [large, small]     # the largest first
    assert pieces[0]["image_id"] == "A" and pieces[0]["captured_at"] == NOW - 3 * HOUR and pieces[0]["outline"] == OUTLINE

def test_stats_count_the_answers(db):
    a, b, c, d = found(db, "A", slick(4), slick(3), slick(2), slick(1))
    confirm(db, a)
    answer(db, b, "not_oil")
    answer(db, b, "unsure", who="reviewer-2")
    answer(db, c, "oil", incident="SLICK-1")
    answer(db, c, "not_oil")                     # the same person changes their mind
    answer(db, c, "not_oil", who="reviewer-2")
    stats = db.stats()
    assert [stats[f"candidates_{state}"] for state in ("waiting", "oil", "not_oil", "unsure")] == [1, 1, 1, 1]
    assert (stats["answered_by_two"], stats["two_agree"]) == (2, 1)

def test_how_long_finds_have_waited(db):
    assert db.waiting_for_review() == {"waiting": 0, "oldest_waiting_at": None}
    first, _ = found(db, "A", slick(2), slick(1), captured=NOW - 900 * HOUR)
    assert db.waiting_for_review() == {"waiting": 2, "oldest_waiting_at": NOW}   # since it was found
    answer(db, first, "not_oil")
    assert db.waiting_for_review()["waiting"] == 1
