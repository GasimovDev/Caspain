"""Who may send images: the setting SATELLITE_KEYS."""
import logging

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from api.auth import require_admin_key, require_reviewer, require_satellite, reviewing_problem, sending_problem

KAZSAR, OTHER = "kazsar-key-0123456789-abc", "zebra:key/0123456789+xyz="
ANNA, ADMIN = "anna-key-0123456789-abc", "the-admin-key-0123456789"
KEYS = f"kazsar-1:{KAZSAR},Other_2:{OTHER}"

@pytest.fixture
def ask(monkeypatch):
    """Calls one of the three doors with a key. The setting for satellites can be given."""
    app = FastAPI()
    @app.get("/send")
    def send(name: str = Depends(require_satellite)):
        return {"name": name}
    @app.get("/review")
    def review(name: str = Depends(require_reviewer)):
        return {"name": name}
    @app.get("/admin", dependencies=[Depends(require_admin_key)])
    def admin():
        return {"name": "admin"}
    monkeypatch.setenv("ADMIN_API_KEY", ADMIN)
    monkeypatch.setenv("REVIEWER_KEYS", f"reviewer-1:{ANNA}")
    def call(key=None, setting=KEYS, door="/send"):
        monkeypatch.setenv("SATELLITE_KEYS", setting)
        return TestClient(app).get(door, headers={} if key is None else {"X-API-Key": key})
    return call

def test_each_key_gives_its_satellite(ask):
    assert ask(KAZSAR).json() == {"name": "kazsar-1"} and ask(OTHER).json() == {"name": "Other_2"}
    assert sending_problem() is None

def test_every_key_opens_only_its_own_door(ask):
    opened = {(who, door): ask(key, door=door).status_code for door in ("/send", "/review", "/admin")
              for who, key in (("/send", KAZSAR), ("/review", ANNA), ("/admin", ADMIN))}
    assert opened == {(who, door): 200 if who == door else 401 for who, door in opened}

@pytest.mark.parametrize("key", [None, "", "wrong", KAZSAR[:-1], KAZSAR + "x", "kazsar-1", f"kazsar-1:{KAZSAR}", KEYS,
                                 "ключ".encode()])
def test_any_other_key_is_refused(ask, key):
    answer = ask(key)
    assert answer.status_code == 401 and answer.json() == {"detail": "Satellite key missing or wrong."}

@pytest.mark.parametrize("setting,reason", [
    ("", "SATELLITE_KEYS is not set"), (KEYS + ",", "Part 3 is empty"), (KAZSAR, "Part 1 is not written as name:key"),
    (f"kazsar 1:{KAZSAR}", "Part 1 has a name"), (f"a:{KAZSAR},b:{OTHER[:19]}", "Part 2 has a key"),
    (f"a:{KAZSAR},A:{OTHER}", "Part 2 has the same name"), (f"a:{KAZSAR},b:{KAZSAR}", "Part 2 has the same key"),
    (f"a:{KAZSAR},b:{ADMIN}", "Part 2 has the same key as ADMIN_API_KEY"),
    (f"a:{KAZSAR},b:{ANNA}", "Part 2 has the same key as REVIEWER_KEYS"),
    (f"sentinel-1a:{KAZSAR}", "Part 1 has a name that starts with sentinel-1"),
    (f"a:{KAZSAR},Sentinel-1:{OTHER}", "Part 2 has a name that starts with sentinel-1")])
def test_wrong_setting_closes_only_sending(ask, caplog, setting, reason):
    caplog.set_level(logging.DEBUG)
    answer = ask(KAZSAR, setting)
    assert answer.status_code == 503 and answer.json() == {"detail": "Sending images is not set up on this server."}
    assert reason in sending_problem() and reason in caplog.text
    for secret in (KAZSAR, OTHER, "kazsar", "ebra", "0123456789", "admin-key", "anna"):
        assert secret not in caplog.text + answer.text
    assert ask(ANNA, setting, "/review").status_code == 200 and ask(ADMIN, setting, "/admin").status_code == 200
    assert reviewing_problem() is None

@pytest.mark.parametrize("reviewers", ["", "nonsense", f"a:{ANNA},", f"a b:{ANNA}"])
def test_a_wrong_setting_for_reviewers_leaves_sending_open(ask, monkeypatch, reviewers):
    monkeypatch.setenv("REVIEWER_KEYS", reviewers)
    assert ask(KAZSAR).status_code == 200 and reviewing_problem() is not None

def test_a_shared_key_is_found_also_when_the_setting_for_reviewers_is_wrong(ask, monkeypatch):
    monkeypatch.setenv("REVIEWER_KEYS", f"a b:{KAZSAR},")
    assert ask(KAZSAR).status_code == 503 and "same key as REVIEWER_KEYS" in sending_problem()
