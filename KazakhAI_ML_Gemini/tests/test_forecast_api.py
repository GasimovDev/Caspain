"""The forecast, the criticality and the risk in the API."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from src.forecasting.run import make_forecast
from src.review import review
from src.storage.db import Database
from test_checks_storage import NOW
from test_forecast_run import OPEN_SEA, STEPPE, confirmed, few_runs, weather  # noqa: F401  (two are fixtures)

_made = []          # what one forecast stores. It takes some seconds, so it is calculated once


@pytest.fixture
def slick(client, db, weather, monkeypatch):  # noqa: F811
    """An incident 13 km west of Aktau with wind towards the land, and its forecast."""
    client.name = confirmed(db)
    if not _made:
        real = Database.save_forecast
        monkeypatch.setattr(Database, "save_forecast", lambda *given: (_made.append(given[2:]), real(*given)))
        make_forecast(db, db.forecasts_due(NOW)[0], NOW)
    else:
        db.save_forecast(client.name, *_made[0])
    return client


def seen_hours_ago(db, **hours):
    """Slicks count as fresh by the clock of the computer, so a test says how old each of them is."""
    for name, ago in hours.items():
        db._run("UPDATE incidents SET detected_at = now() - make_interval(hours => %s) WHERE image_id = %s", (ago, name))


def forecast(client, days="", name=None, page="incidents/{}/forecast"):
    return client.get(f"/api/v1/{page.format(name or client.name)}{f'?days={days}' if days else ''}")


@pytest.mark.parametrize("days, hours", [("", [*range(0, 73, 6)]), (1, [0, 6, 12, 18, 24]), (2, [*range(0, 49, 6)]),
                                         (3, [*range(0, 73, 6)]), (7, [*range(0, 73, 6), 96, 120, 144, 168])])
def test_a_person_chooses_the_days(slick, days, hours):
    body = forecast(slick, days).json()
    assert body["days"] == (days or 3) and [frame["hours"] for frame in body["forecast"]] == hours
    assert body["labels"] == ["wind_only", "not_validated"] and body["incident_id"] == slick.name
    assert all(frame["possible_area"]["type"] == "MultiPolygon" for frame in body["forecast"][:5])
    assert [frame["likely_area"] is None for frame in body["forecast"]] == [frame["beached_fraction"] > 0.5 for frame in body["forecast"]]
    assert (body["warning"] is not None) == (days == 7)


def test_seven_days_come_with_a_warning_and_the_same_criticality(slick):
    before = slick.get(f"/api/v1/incidents/{slick.name}").json()["incident"]
    answer = forecast(slick, 7)
    assert "rough" in answer.json()["warning"] and len(answer.content) < 1_000_000
    assert slick.get(f"/api/v1/incidents/{slick.name}").json()["incident"] == before and before["priority_score"] > 0


@pytest.mark.parametrize("days", [0, 4, 14, 30, -1])
def test_other_days_are_refused_with_the_reason(slick, days):
    for page in ("incidents/{}/forecast", "forecast/trajectory/{}"):
        answer = slick.get(f"/api/v1/{page.format(slick.name)}?days={days}")
        assert answer.status_code == 422 and "1, 2, 3 or 7" in answer.json()["detail"]


def test_the_shore_and_the_places(slick):
    short, long = forecast(slick, 1).json(), forecast(slick, 7).json()
    stretch = short["shore"][0]
    assert set(stretch) == {"latitude", "longitude", "dry_seabed", "chance_percent", "first_hour"}
    assert 20 < stretch["chance_percent"] <= 100 and 0 < stretch["first_hour"] <= 24
    aktau = next(place for place in short["places"] if place["id"] == "PORT_AKTAU")
    assert aktau["name"] == "Port of Aktau" and aktau["kind"] == "port" and aktau["country"] == "Kazakhstan"
    assert len(long["shore"]) >= len(short["shore"]) and all(one["chance_percent"] >= 5 for one in short["shore"] + long["shore"])
    assert all(one["first_hour"] is None or one["first_hour"] <= 24 for one in short["shore"] + short["places"])
    assert short["attribution"] == "© OpenStreetMap contributors"


def test_how_it_was_made(slick):
    body = forecast(slick).json()
    assert body["wind"] == {"source": "NOAA GFS, run of 2026-12-28 06:00 UTC", "run": "2026-12-28T06:00:00Z"}
    assert (body["starts_at"], body["made_at"], body["under_ice"]) == ("2026-12-28T09:00:00Z", "2026-12-28T12:00:00Z", False)
    assert body["runs"] == 20


def test_ice_is_a_warning(slick, db):
    db._run("UPDATE forecast_runs SET under_ice = TRUE")
    assert "ice" in forecast(slick).json()["warning"]
    assert "ice" in forecast(slick, 7).json()["warning"] and "rough" in forecast(slick, 7).json()["warning"]


def test_the_animation_keeps_its_old_names(slick):
    body = forecast(slick, 2, page="forecast/trajectory/{}").json()
    assert body["data_type"] == "prediction_map_trajectory" and body["days"] == 2
    about = body["simulation_metadata"]
    assert (about["total_duration_days"], about["particle_count"]) == (2, 500) and about["origin_coordinates"][0] == pytest.approx(43.6, abs=0.02)
    frames = body["animation_frames"]
    assert [(frame["step"], frame["day"]) for frame in frames] == [(step, step / 4) for step in range(9)]
    for frame in frames:
        assert frame["active_particles"] + frame["beached_particles"] == 500 and frame["remaining_floating_oil_tons"] is None
        assert {"centroid_lat", "centroid_lon", "dispersion_radius_km", "likely_area", "possible_area"} <= set(frame)


def test_the_incident_has_its_criticality(slick):
    (incident,) = slick.get("/api/v1/incidents?min_priority=35").json()["incidents"]
    assert incident["urgency_classification"] in ("high", "moderate") and incident["coastline_distance_m"] > 1000
    assert {"size", "distance", "coast_time", "place_time", "confidence", "raised_by_size", "hours_to_coast",
            "hours_to_place"} == set(incident["priority_factors"])
    frames = slick.get(f"/api/v1/incidents/{slick.name}").json()["forecasts"]
    assert len(frames) == 17 and "possible_area" not in frames[0]           # the areas are large, and have their own address


def test_the_risk_for_ports(slick, db):
    seen_hours_ago(db, A=3)
    rows = slick.get(f"/api/v1/incidents/{slick.name}/risk").json()["risk_scores"]
    aktau = next(row for row in rows if row["asset_id"] == "PORT_AKTAU")
    place = next(place for place in forecast(slick, 3).json()["places"] if place["id"] == "PORT_AKTAU")
    assert aktau["risk_score"] == place["chance_percent"] and aktau["arrival_days"] == pytest.approx(place["first_hour"] / 24, abs=0.01)
    assert aktau["asset"]["name"] == "Port of Aktau" and aktau["asset"]["source"].startswith("OpenStreetMap")
    assert [row["risk_score"] for row in rows] == sorted((row["risk_score"] for row in rows), reverse=True)
    assert slick.get("/api/v1/oil-gas/risk?category=port&country=Kazakhstan").json()["returned"] >= 1


def test_an_old_slick_is_no_emergency(slick, db):
    old = slick.name
    fresh = confirmed(db, outline=OPEN_SEA, name="B")
    db.save_forecast(fresh, *_made[0])
    db._run("UPDATE incidents SET priority_score = 20 WHERE incident_id = %s", (fresh,))
    db._run("UPDATE risk_scores SET risk_score = risk_score / 2 WHERE incident_id = %s", (fresh,))
    waits = confirmed(db, outline=OPEN_SEA, name="C")
    seen_hours_ago(db, A=73, B=71, C=5)
    assert [one["incident_id"] for one in slick.get("/api/v1/incidents").json()["incidents"]] == [fresh, waits, old]
    assert [one["incident_id"] for one in slick.get("/api/v1/incidents?limit=1").json()["incidents"]] == [fresh]
    rows = slick.get("/api/v1/oil-gas/risk").json()["risk_scores"]
    assert {row["incident_id"] for row in rows} == {fresh} and rows[0]["detected_at"] == db.incident_by_id(fresh)["detected_at"].isoformat().replace("+00:00", "Z")
    assert slick.get("/api/v1/stats").json()["stats"]["max_priority_score"] == 20
    assert slick.get(f"/api/v1/incidents/{old}/risk").json()["risk_scores"]         # asked for by name, it is there
    assert {event["incident_id"]: event["status"] for event in slick.get("/api/v1/timeline").json()["events"]} == {old: "past", fresh: "active"}


def test_every_answer_with_a_forecast_says_how_sure_it_is(slick, db):
    week = forecast(slick, 7).json()["warning"]
    detail = f"/api/v1/incidents/{slick.name}"
    for page, warning in (("/api/v1/timeline", week), ("/api/v1/timeline?end_day=3", None), (detail, week)):
        body = slick.get(page).json()
        assert (body["labels"], body["warning"]) == (["wind_only", "not_validated"], warning), page
    db._run("UPDATE forecast_runs SET under_ice = TRUE")
    assert slick.get(detail).json()["warning"] == slick.get("/api/v1/timeline").json()["warning"] == forecast(slick, 7).json()["warning"] != week
    assert "ice" in slick.get("/api/v1/timeline?end_day=3").json()["warning"]
    db.forget_forecast(slick.name)
    for page in ("/api/v1/timeline", detail):
        body = slick.get(page).json()
        assert body["labels"] == [] and body["warning"] is None


@pytest.mark.parametrize("page", ["incidents/{}/forecast", "forecast/trajectory/{}", "incidents/{}"])
def test_an_answer_of_a_reviewer_does_not_mix_two_forecasts(slick, db, monkeypatch, page):
    """Somebody corrects the slick while its forecast is read. The answer is from before, or it says that there is none."""
    before = forecast(slick, page=page)
    real, other = Database.forecast_run, ThreadPoolExecutor(1)

    def read(self, name):
        run = real(self, name)
        other.submit(self.forget_forecast, name).result(timeout=10)
        return run
    monkeypatch.setattr(Database, "forecast_run", read)
    during, after = forecast(slick, page=page), forecast(slick, page=page)
    assert during.status_code == 200 and during.json() == before.json()
    assert after.status_code == 404 or after.json()["forecasts"] == []


def test_the_timeline(slick):
    events = slick.get("/api/v1/timeline").json()["events"]
    assert [event["forecast_day"] for event in events][-4:] == [4, 5, 6, 7] and len(events) == 17
    assert "possible_area" not in events[0] and events[0]["priority_score"] > 0
    assert len(slick.get("/api/v1/timeline?start_day=1&end_day=2").json()["events"]) == 5


def test_health_says_how_fresh_the_wind_is(slick, db):
    confirmed(db, outline=OPEN_SEA, name="B")
    body = slick.get("/api/v1/health").json()
    assert body["active_models"]["drift_forecast"] == body["active_models"]["cleanup_priority"] == "available"
    assert body["forecasts"] == {"made": 1, "waiting": 1, "newest_wind_run": "2026-12-28T06:00:00Z"}


def test_why_there_is_no_forecast(client, db, weather):  # noqa: F811
    def reason(name):
        answers = {(answer.status_code, answer.json()["detail"]) for answer in (
            forecast(client, name=name), forecast(client, name=name, page="forecast/trajectory/{}"))}
        ((status, detail),) = answers
        assert status == 404
        return detail
    assert reason("SLICK-20261228-999") == "Incident SLICK-20261228-999 not found."
    algae = confirmed(db, answer="algae", name="A")
    assert reason(algae) == "There is no forecast for this type of pollution."
    waits = confirmed(db, name="B")
    assert "not ready yet" in reason(waits)
    review(db, db.patches_of_incident(waits)[0]["patch_id"], "reviewer-1", "not_oil", None, None, NOW)
    assert "withdrawn" in reason(waits)
    away = confirmed(db, outline=STEPPE, name="C")
    make_forecast(db, db.forecasts_due(NOW)[0], NOW)
    assert "more than 3 km from the sea" in reason(away)
    for name in (algae, waits, away):
        assert client.get(f"/api/v1/incidents/{name}").json()["incident"]["priority_score"] is None


def test_a_forecast_without_an_asset_on_the_way(slick, db):
    db._run("DELETE FROM risk_scores")
    answer = slick.get(f"/api/v1/incidents/{slick.name}/risk")
    assert answer.status_code == 404 and "within 72 hours" in answer.json()["detail"]
