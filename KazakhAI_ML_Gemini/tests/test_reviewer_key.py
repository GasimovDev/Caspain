"""Who may answer: the setting REVIEWER_KEYS."""
import logging

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from api.auth import require_reviewer, reviewing_problem

ANNA, BORIS = "anna-key-0123456789-abc", "boris:key/0123456789+xyz="
KEYS = f"reviewer-1:{ANNA},Boris_2:{BORIS}"

@pytest.fixture
def ask(monkeypatch):
    """Calls an address for reviewers with a key. The setting can be given."""
    app = FastAPI()
    @app.get("/who")
    def who(name: str = Depends(require_reviewer)):
        return {"name": name}
    monkeypatch.setenv("ADMIN_API_KEY", "the-admin-key-0123456789")
    def call(key=None, setting=KEYS):
        monkeypatch.setenv("REVIEWER_KEYS", setting)
        return TestClient(app).get("/who", headers={} if key is None else {"X-API-Key": key})
    return call

def test_each_key_gives_its_name(ask):
    assert ask(ANNA).json() == {"name": "reviewer-1"} and ask(BORIS).json() == {"name": "Boris_2"}
    assert reviewing_problem() is None

@pytest.mark.parametrize("key", [None, "", "wrong", ANNA[:-1], ANNA + "x", "reviewer-1", f"reviewer-1:{ANNA}", KEYS,
                                 "the-admin-key-0123456789", "ключ".encode()])
def test_any_other_key_is_refused(ask, key):
    answer = ask(key)
    assert answer.status_code == 401 and answer.json() == {"detail": "Reviewer key missing or wrong."}

def test_spaces_and_line_breaks_are_forgiven(ask):
    assert ask(BORIS, f"  reviewer-1 : {ANNA} ,\n Boris_2: {BORIS}\n").json() == {"name": "Boris_2"}

@pytest.mark.parametrize("setting,reason", [
    ("", "REVIEWER_KEYS is not set"), ("  ", "REVIEWER_KEYS is not set"),
    (KEYS + ",", "Part 3 is empty"), (f"reviewer-1:{ANNA},,b:{BORIS}", "Part 2 is empty"),
    (ANNA, "Part 1 is not written as name:key"),
    (f"reviewer 1:{ANNA}", "Part 1 has a name"), (f":{ANNA}", "Part 1 has a name"), (f"{'a' * 31}:{ANNA}", "Part 1 has a name"),
    (f'"reviewer-1:{ANNA}"', "Part 1 has a name"), (f"{ANNA}:reviewer-1", "Part 1 has a key"),
    (f"a:{ANNA},b:{ANNA[:19]}", "Part 2 has a key"), (f"a:{ANNA} {BORIS}", "Part 1 has a key"),
    (f"a:{'ключ' * 6}", "Part 1 has a key"),
    (f"a:{ANNA},A:{BORIS}", "Part 2 has the same name"), (f"a:{ANNA},b:{ANNA}", "Part 2 has the same key"),
    (f"a:{ANNA},b:the-admin-key-0123456789", "Part 2 has the same key as ADMIN_API_KEY")])
def test_wrong_setting_closes_reviewing(ask, caplog, setting, reason):
    caplog.set_level(logging.DEBUG)
    answer = ask(ANNA, setting)
    assert answer.status_code == 503 and answer.json() == {"detail": "Reviewing is not set up on this server."}
    assert reason in reviewing_problem() and reason in caplog.text
    for secret in (ANNA, BORIS, "anna", "oris", "0123456789", "ключ", "admin-key"):
        assert secret not in caplog.text + answer.text

def test_reviewer_key_does_not_open_admin(client, monkeypatch):
    monkeypatch.setenv("REVIEWER_KEYS", KEYS)
    assert client.post("/api/v1/admin/refresh", headers={"X-API-Key": ANNA}).status_code == 401
