# Build plan, step 1: clean start

Dec 28, 2026

After this step the backend shows nothing invented: the incident list starts empty, paused panels say “not available”, wind speed is right, and admin addresses need a key. It carries out step 1 of the approved [Caspian backend design](../specs/2026-12-28-caspian-backend-design.md).

**Merging is your decision.** If Railway deploys from the main branch, merging this pull request empties the live demo. Tell the frontend team first. The old demo stays as the first commit of this repo, [`7ce7362`](https://github.com/GasimovDev/Caspain/tree/7ce73623a7729f465c8324a03fce98d3d988d28d).

## Roadmap

Only step 1 is planned in detail here. Each later step gets its own short plan when we reach it, because it depends on what the step before it shows.

| Step | What you will be able to see | What it needs from you |
| --- | --- | --- |
| 1. Clean start | An honest, mostly empty backend | Your go-ahead, and a word with the frontend team |
| 2. Real images | A list of radar images that fills by itself | A Copernicus login and a PostgreSQL database in the hosting settings |
| 3. First detector | The August 2025 slick outlined on its real image | Nothing |
| 4. Human check | Your team confirming or rejecting patches | Two people to review, and one review screen from the frontend team |
| 5. Drift and ranking | A 3-day forecast and a score with its reasons | A choice of wind source for the final product |
| 6. Trained detector | A comparison of the two detectors on the same images | A computer with a graphics card |
| 7. Proof run | A short evidence report | The server left running for 14 days |

## Rules for every task

- Python 3.11 or newer. The server keeps its three dependencies: fastapi, uvicorn and pydantic.
- Every address in frontend\_integ.md keeps its path and its list and object names. Values may become null or empty, but names never disappear.
- No invented value is ever stored or returned. Missing data is null, an empty list, status “not\_available” or a 404.
- SQLite stays in this step. PostgreSQL comes with step 2, when a second process starts writing.
- Work happens on the branch `clean-start`, with one commit per task. Run tests from `KazakhAI_ML_Gemini` with `python -m pytest -q`.
- For agentic workers: use superpowers:executing-plans or superpowers:subagent-driven-development, task by task.

### What is most likely to go wrong

Each of these has a test in the task named beside it.

1. The live server has a saved database full of demo rows. They must be deleted once, and real incidents must never be deleted (task 2).
2. Someone opens an old demo incident such as `SPILL_2026_001_BAKU_HARBOR`. They must get a 404, not another spill’s forecast (task 3).
3. The frontend reads a list that is now empty. The name must still be there (task 3).
4. The weather service is slow or down. The API must keep answering, and nothing may be filled in (task 4).
5. The admin key was never set, or someone sends odd characters. The answer must be a clean refusal, not a crash or open access (task 5).

## Files that change

Paths are inside `KazakhAI_ML_Gemini` unless they start with `pipeline` or say “repo root”.

| File | Change |
| --- | --- |
| tests/conftest.py, tests/test\_\*.py, requirements-dev.txt | New. This app has no tests today |
| api/responses.py | New. Builds the “not available” answer |
| api/auth.py | New. Checks the admin key |
| api/app.py | Honest answers, no fixed detection, no demo defaults |
| src/storage/db.py | Seeding removed, one-time purge added, air temperature column added |
| src/pipeline/bootstrap.py | Only purge, assets and risk remain |
| src/ingestion/weather\_ingest.py | Right units, no made-up fallback, no long lock |
| src/infrastructure/assets.py | Dollar values removed |
| src/pipeline/priority\_engine.py, src/forecasting/simulate\_drift.py | Demo blocks at the bottom removed. The engines wait for step 5 |
| src/pipeline/anomaly\_detector.py, trend\_analysis.py, energy\_impact.py, risk\_heatmap.py | Deleted. They generate the paused panels |
| src/checkpoints/, src/models/, src/ingestion/contract\_loader.py, verify\_ai\_engine.py, data/kazakh\_ai.db | Deleted. Demo data, the model that finds no oil, and the script that calls it verified |
| pipeline/marine\_dataset/build\_real\_dataset.py, data/processed/, data/manifests/ | Deleted. The wrong oil labels and the lists built from them |
| README files, frontend\_integ.md, Dockerfile, railway.toml, setup scripts, requirements.txt (some at repo root) | Text brought in line |
| REMAINING\_PROJECT\_TASKS.md (repo root) | Deleted. Replaced by the design and this plan under docs/superpowers |

The tag `demo-2026-08` keeps a copy of everything deleted here.

## Task 1: save the demo and add tests

**Produces:** the pytest fixture `client`, a `TestClient` on a temporary database with no network, and the constant `ADMIN_KEY = "test-admin-key"` in `tests/conftest.py`.

```python
# tests/conftest.py
import pytest
from fastapi.testclient import TestClient

ADMIN_KEY = "test-admin-key"
STATION = {"wind_speed_ms": 5.0, "wind_direction_deg": 90.0,
           "rainfall_mm": 0.0, "sea_surface_temp_c": 10.0}

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("ADMIN_API_KEY", ADMIN_KEY)
    import api.app as app_module
    from src.ingestion import weather_ingest
    monkeypatch.setattr(app_module, "_db", None)
    monkeypatch.setattr(weather_ingest, "_fetch_station",
                        lambda lat, lon, timeout=15: dict(STATION))
    with TestClient(app_module.app) as c:
        yield c
```

```python
# tests/test_routes.py
import pytest

GET_ROUTES = ["/", "/api/v1", "/api/v1/health", "/api/v1/incidents",
    "/api/v1/incidents/index", "/api/v1/energy-impact", "/api/v1/oil-gas/risk",
    "/api/v1/assets", "/api/v1/stats", "/api/v1/trends", "/api/v1/trends/sea-level",
    "/api/v1/anomalies", "/api/v1/timeline", "/api/v1/weather", "/api/v1/heatmap/grid"]

@pytest.mark.parametrize("path", GET_ROUTES)
def test_documented_route_answers(client, path):
    assert client.get(path).status_code == 200
```

- [ ] Tag commit `d78be8f` as `demo-2026-08` and push the tag. Check it with `git ls-remote --tags origin`.
- [ ] Create the branch `clean-start` from `main`.
- [ ] Add `requirements-dev.txt` with `-r requirements-server.txt`, `pytest` and `httpx`, then the two files above.
- [ ] Run the tests. Expected: 15 passed. This was already tried on a copy of today’s code, so any failure means the setup is wrong.
- [ ] Commit: “Add route tests for the current API”.

## Task 2: remove invented records

**Produces:** `CaspianDatabase.purge_demo_data(self) -> bool` in `src/storage/db.py`, and `run_full_refresh(db) -> dict` with exactly the keys `status`, `stats` and `risk`.

```python
# tests/test_purge.py
from src.pipeline.bootstrap import run_full_refresh
from src.storage.db import CaspianDatabase

PURGED = ["incidents", "forecasts", "risk_scores", "energy_impacts", "heatmap_cells",
          "anomaly_masks", "sea_level", "trends", "weather_history"]

def rows(db, table):
    return db.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

def old_demo_db(path):
    db = CaspianDatabase(path)
    db.conn.execute("INSERT INTO schema_version (version) VALUES (1)")
    db.upsert_incident({"incident_id": "SPILL_2026_001_BAKU_HARBOR", "status": "active"})
    db.insert_forecast({"incident_id": "SPILL_2026_001_BAKU_HARBOR", "horizon_week": 1})
    db.upsert_sea_level({"period": "2016", "level_cm": 0.0})
    db.insert_weather({"observed_at": "2026-08-05", "wind_speed_ms": 20.0})
    db.commit()
    return db

def test_fresh_start_is_empty(tmp_path):
    db = CaspianDatabase(tmp_path / "a.db")
    assert set(run_full_refresh(db)) == {"status", "stats", "risk"}
    assert all(rows(db, t) == 0 for t in PURGED)
    assert rows(db, "infrastructure") == 23

def test_saved_demo_rows_are_deleted(tmp_path):
    db = old_demo_db(tmp_path / "b.db")
    assert db.purge_demo_data() is True
    assert all(rows(db, t) == 0 for t in PURGED)

def test_real_incident_survives_later_restarts(tmp_path):
    db = old_demo_db(tmp_path / "c.db")
    run_full_refresh(db)
    db.upsert_incident({"incident_id": "S1-REAL-1", "status": "active",
                        "coordinates_lat": 42.0, "coordinates_lon": 51.0})
    db.commit()
    db.close()
    again = CaspianDatabase(tmp_path / "c.db")
    run_full_refresh(again)
    assert again.purge_demo_data() is False
    assert [i["incident_id"] for i in again.all_incidents()] == ["S1-REAL-1"]
```

- [ ] Add the tests and run them. Expected: 3 failed.
- [ ] In `db.py`, add `DATA_VERSION = 2`. `purge_demo_data` returns False when `_schema_version() >= 2`. Otherwise it deletes all rows from the nine tables, child tables before `incidents`, records version 2 in the same transaction, and returns True.
- [ ] Delete `load_checkpoint_json`, `seed_from_checkpoints`, `_seed_from_checkpoints_locked`, `_type_from_incident`, `mark_seeded`, `is_seeded` and `SEED_VERSION`.
- [ ] Reduce `_run_full_refresh_locked` to purge, asset list and `OilGasRiskEngine.recompute_all()`.
- [ ] Delete the files marked “Deleted” in the table above, except REMAINING\_PROJECT\_TASKS.md, and the `__main__` blocks of `priority_engine.py` and `simulate_drift.py`.
- [ ] Run the tests. Expected: `test_purge.py` passes, and `/api/v1/heatmap/grid` now fails because its file is gone. Task 3 fixes it.
- [ ] Run the pipeline’s own tests in `pipeline/marine_dataset`. Expected: 115 passed.
- [ ] Commit: “Remove demo records and purge saved ones once”.

## Task 3: honest API answers

**Produces:** `not_available(data_type: str, reason: str, **empty) -> dict` in `api/responses.py`. It returns `status` “not\_available”, then `data_type`, `reason` and the empty fields given.

The paused addresses answer 200 with these exact values:

| Address | Reason text | Empty fields |
| --- | --- | --- |
| /energy-impact | Savings are not calculated yet. No measured data supports them. | incidents: {} |
| /trends | Trends are not available yet. No measured series is connected. | sea\_level, exposed\_area, pollution\_statistics, projections: \[\] |
| /trends/sea-level | Sea level is not available yet. No measured series is connected. | records: \[\] |
| /anomalies | Water quality checks are not available yet. | masks: \[\], count: 0 |
| /heatmap/grid | The risk map is not available yet. It needs confirmed slicks. | grid\_cells: \[\] |

```python
# tests/test_honest_answers.py
from pathlib import Path
import pytest

PAUSED = {"energy-impact": {"incidents": {}},
          "trends": {"sea_level": [], "exposed_area": [],
                     "pollution_statistics": [], "projections": []},
          "trends/sea-level": {"records": []},
          "anomalies": {"masks": [], "count": 0},
          "heatmap/grid": {"grid_cells": []}}

@pytest.mark.parametrize("path,empty", PAUSED.items())
def test_paused_panel_says_so(client, path, empty):
    body = client.get(f"/api/v1/{path}").json()
    assert body["status"] == "not_available"
    assert body["reason"]
    assert {k: body[k] for k in empty} == empty

def test_empty_lists_keep_their_names(client):
    assert client.get("/api/v1/incidents").json()["incidents"] == []
    assert client.get("/api/v1/oil-gas/risk").json()["risk_scores"] == []
    assert client.get("/api/v1/timeline").json()["events"] == []

@pytest.mark.parametrize("path", ["incidents/{}", "incidents/{}/forecast",
                                  "incidents/{}/risk", "forecast/trajectory/{}"])
def test_old_demo_incident_is_gone(client, path):
    url = "/api/v1/" + path.format("SPILL_2026_001_BAKU_HARBOR")
    assert client.get(url).status_code == 404

def test_detection_does_not_invent_oil(client):
    r = client.post("/api/v1/detect/segment", json={"scene_id": "ANY", "latitude": 55.75, "longitude": 37.62})
    assert r.status_code == 404
    assert r.json()["detail"] == "Image ANY has not been checked."

def test_health_makes_no_accuracy_claim(client):
    body = client.get("/api/v1/health").json()
    assert set(body["active_models"].values()) == {"not_available"}
    assert "IoU" not in str(body) and "streamed_checkpoints" not in body

def test_dollar_values_are_null(client):
    stats = client.get("/api/v1/stats").json()["stats"]
    assert stats["total_maintenance_savings_usd"] is None
    assert stats["total_disruption_avoided_usd"] is None
    assets = client.get("/api/v1/assets").json()["assets"]
    assert len(assets) == 23 and all(a["replacement_value_usd"] is None for a in assets)

def test_no_demo_ids_left_in_code():
    root = Path(__file__).resolve().parent.parent
    code = "".join(p.read_text(encoding="utf-8") for d in ("api", "src") for p in (root / d).rglob("*.py"))
    assert "SPILL_2026" not in code and "OBS_2026" not in code
```

- [ ] Add the tests and run them. Expected: failures in every test that names a paused panel, detection, health or dollar values.
- [ ] Write `api/responses.py` and use it for the five paused addresses.
- [ ] `/health`: set `active_models` to `slick_detection`, `drift_forecast` and `cleanup_priority`, all “not\_available”. Remove `streamed_checkpoints`. Set the app version to `3.0.0` and use it for `api_version`.
- [ ] `/forecast/trajectory/{id}`: no default ID. Always 404 with “No drift forecast for {id}.” until step 5.
- [ ] `/detect/segment`: 404 as tested. The request still rejects impossible coordinates with 422.
- [ ] Drop the value column in `assets.py` and return null for `replacement_value_usd`. In `stats()`, return null for the two dollar totals.
- [ ] Remove `_load_checkpoint_json`, `CHECKPOINTS_DIR` and the `__main__` block from `app.py`.
- [ ] Run all tests. Expected: all pass.
- [ ] Commit: “Answer honestly when there is no data”.

## Task 4: correct weather

Today the database is locked while six stations are fetched one after another. In a trial with half a second per station, a simple read waited 2.9 seconds. With the current 15-second limit per station, the API could freeze for 90.

**Produces:** `ingest_weather(db: CaspianDatabase | None = None) -> dict` with the keys `status`, `stations`, `failed`, `source` and `observed_at`, and a new column `air_temp_c` in `weather_history`.

```python
# tests/test_weather.py
import io, json, sqlite3, threading
from fastapi.testclient import TestClient
from src.ingestion import weather_ingest as w
from src.storage.db import CaspianDatabase

GOOD = {"wind_speed_10m": 6.5, "wind_direction_10m": 120,
        "temperature_2m": 4.2, "precipitation": 0.0}

def reply(monkeypatch, current, unit="m/s"):
    body = json.dumps({"current_units": {"wind_speed_10m": unit}, "current": current}).encode()
    monkeypatch.setattr(w.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(body))

def test_wind_is_requested_in_metres_per_second():
    assert "wind_speed_unit=ms" in w.API_URL

def test_air_temperature_is_not_sea_temperature(monkeypatch):
    reply(monkeypatch, GOOD)
    assert w._fetch_station(43.65, 51.26) == {
        "wind_speed_ms": 6.5, "wind_direction_deg": 120, "rainfall_mm": 0.0,
        "air_temp_c": 4.2, "sea_surface_temp_c": None}

def test_wrong_unit_or_missing_wind_is_refused(monkeypatch):
    reply(monkeypatch, GOOD, unit="km/h")
    assert w._fetch_station(43.65, 51.26) is None
    reply(monkeypatch, {**GOOD, "wind_speed_10m": None})
    assert w._fetch_station(43.65, 51.26) is None

def test_failed_stations_store_nothing(tmp_path, monkeypatch):
    db = CaspianDatabase(tmp_path / "a.db")
    monkeypatch.setattr(w, "_fetch_station", lambda lat, lon, timeout=15: None)
    result = w.ingest_weather(db)
    assert (result["status"], result["stations"], len(result["failed"])) == ("error", 0, 6)
    assert db.stats()["weather_records"] == 0

def test_api_can_read_while_weather_is_slow(tmp_path, monkeypatch):
    db, finished = CaspianDatabase(tmp_path / "b.db"), []
    def fetch(lat, lon, timeout=15):
        t = threading.Thread(target=db.stats)
        t.start()
        t.join(timeout=0.5)
        finished.append(not t.is_alive())
    monkeypatch.setattr(w, "_fetch_station", fetch)
    w.ingest_weather(db)
    assert finished == [True] * 6

def test_startup_does_not_wait_for_weather(tmp_path, monkeypatch):
    import api.app as app_module
    threads = []
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "c.db"))
    monkeypatch.setattr(app_module, "_db", None)
    monkeypatch.setattr(w, "_fetch_station", lambda lat, lon, timeout=15:
                        threads.append(threading.current_thread().name))
    with TestClient(app_module.app) as c:
        assert c.get("/api/v1/health").status_code == 200
    assert set(threads) <= {"caspian-scheduler"}

def test_older_database_gets_the_new_column(tmp_path):
    raw = sqlite3.connect(tmp_path / "d.db")
    raw.execute("CREATE TABLE weather_history (record_id INTEGER PRIMARY KEY, observed_at TEXT)")
    raw.commit(); raw.close()
    db = CaspianDatabase(tmp_path / "d.db")
    assert "air_temp_c" in [r[1] for r in db.conn.execute("PRAGMA table_info(weather_history)")]
```

- [ ] Add the tests, and change `sea_surface_temp_c` to `air_temp_c` in the `STATION` value of `conftest.py`. Run them. Expected: 7 failed.
- [ ] Add the column to the table definition, and add it to older databases when they are opened. Store it in `insert_weather`.
- [ ] In `_fetch_station`, ask for metres per second, and return None unless the reply says “m/s” and has a wind speed and direction.
- [ ] Delete `_synthetic_record` and `SYNTH_SEED`. In `ingest_weather`, fetch all stations first, then lock only to write. Status is “success” for six stations, “partial” for one to five, “error” for none. `failed` lists station names.
- [ ] In `app.py`, startup calls `_run_refresh()` only. The scheduler’s first pass collects the weather. Remove the `live=True` arguments.
- [ ] Run all tests. Expected: all pass.
- [ ] Commit: “Store real weather only, in the right units”.

## Task 5: lock the admin addresses

**Produces:** `require_admin_key(x_api_key: str | None = Header(default=None)) -> None` in `api/auth.py`. The key comes from the setting `ADMIN_API_KEY`, and callers send it in the `X-API-Key` header.

```python
# tests/test_admin_key.py
import pytest

ADMIN = ["/api/v1/admin/refresh", "/api/v1/admin/weather"]

@pytest.mark.parametrize("path", ADMIN)
def test_only_the_right_key_opens(client, path):
    assert client.post(path).status_code == 401
    assert client.post(path, headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.post(path, headers={"X-API-Key": "ключ".encode()}).status_code == 401
    assert client.post(path, headers={"X-API-Key": "test-admin-key"}).status_code == 200

@pytest.mark.parametrize("path", ADMIN)
def test_closed_when_no_key_is_set(client, monkeypatch, path):
    monkeypatch.setenv("ADMIN_API_KEY", "")
    assert client.post(path, headers={"X-API-Key": ""}).status_code == 503
```

- [ ] Add the tests and run them. Expected: 4 failed.
- [ ] Write `require_admin_key`. Read the setting on every request. Answer 503 “Admin access is not set up on this server.” when it is blank, and 401 “Admin key missing or wrong.” otherwise. Compare with `secrets.compare_digest` on UTF-8 bytes, because it crashes on non-English text.
- [ ] Attach it to both admin addresses with `dependencies=[Depends(require_admin_key)]`.
- [ ] Run all tests. Expected: all pass.
- [ ] Commit: “Require a key for admin addresses”.

## Task 6: update the guides and open the pull request

```python
# tests/test_guides.py
from pathlib import Path
import pytest

REPO = Path(__file__).resolve().parents[2]
GUIDES = ["README.md", "frontend_integ.md", "KazakhAI_ML_Gemini/README.md"]
OLD_CLAIMS = ["91.00%", "91% IoU", "verify_ai_engine", "synthetic-fallback", "src/checkpoints"]

@pytest.mark.parametrize("name", GUIDES)
def test_guide_has_no_old_claims(name):
    text = (REPO / name).read_text(encoding="utf-8")
    assert [c for c in OLD_CLAIMS if c in text] == []
```

- [ ] Add the test and run it. Expected: 3 failed.
- [ ] `frontend_integ.md`: add a section “What changed in 3.0.0” at the top, listing the paused addresses, the fields that can now be null, the 404 answers and the new `air_temp_c`. Correct the examples below it.
- [ ] In the same guide, remove the advice to call `/admin/refresh` from a “Refresh data” button. A key used in a web page is visible to everyone.
- [ ] Both README files, Dockerfile, railway.toml and the setup scripts: describe what the server does now and name the `ADMIN_API_KEY` setting without a value. Remove torch from `requirements.txt` and keep numpy.
- [ ] Delete `REMAINING_PROJECT_TASKS.md`. Save the design and this plan under `docs/superpowers/specs/2026-12-28-caspian-backend-design.md` and `docs/superpowers/plans/2026-12-28-clean-start.md`.
- [ ] Run all tests. Expected: all pass. Then start the server with `PORT=8123 python run.py` and open `/api/v1/health` and `/api/v1/incidents`. Expected: “ONLINE” and an empty list.
- [ ] Build the Docker image. If Docker is not available, the pull request says it was not tested.
- [ ] Commit, push `clean-start` and open the pull request. Its text says first that merging may empty the live demo. Claude does not merge it.
