"""Tests for the forecast of one incident: what is stored, when it is made again, and when it goes."""
import dataclasses
import shutil
from datetime import datetime, timedelta, timezone

import pytest

import src.storage.db as db_module
from src.detection.conditions import NoWind, WeatherNotReady
from src.detection.kind import Kind
from src.forecasting import run as run_module
from src.forecasting.run import make_forecast
from src.forecasting.settings import SETTINGS
from src.pipeline.bootstrap import run_full_refresh
from src.review import review
from src.storage.db import Database
from test_checks_storage import HOUR, NOW, slick
from test_drift import at, square, wind
from test_reviews_storage import found

SEEN = NOW - 3 * HOUR
OFF_AKTAU, OPEN_SEA, STEPPE = square(*at(51.05, 43.60), 3000), square(*at(51.05, 42.05), 3000), square(*at(53.0, 44.5), 3000)


@pytest.fixture(autouse=True)
def few_runs(monkeypatch):
    monkeypatch.setitem(SETTINGS["drift"], "runs", 20)
    monkeypatch.setitem(SETTINGS["drift"], "particles", 25)


@pytest.fixture
def weather(monkeypatch, db):
    """The wind that the forecast gets. `before` is called while it is read."""
    class Weather:
        newest, blows, before, problem = NOW - 6 * HOUR, wind(east=8), None, None

        def read(self, start, hours, known_at):
            self.asked = start, hours, known_at
            if self.before:
                self.before()
            if self.problem:
                raise self.problem
            first = start.replace(hour=start.hour // 3 * 3, minute=0)
            return dataclasses.replace(self.blows, start=first, newest_run=self.newest)
    here = Weather()
    monkeypatch.setattr(run_module, "wind_for", here.read)
    run_full_refresh(db)            # the assets
    return here


def confirmed(db, outline=OFF_AKTAU, name="A", answer="oil", captured=SEEN, area_km2=9.0):
    longitude, latitude = (sum(values[:4]) / 4 for values in zip(*outline["coordinates"][0]))
    (patch,) = found(db, name, dataclasses.replace(slick(area_km2=area_km2), outline=outline, centre_lat=latitude,
                                                   centre_lon=longitude), captured=captured)
    return review(db, patch, "reviewer-1", answer, None, None, NOW)["incident"]["incident_id"]


def due(db, now=NOW):
    return [incident["incident_id"] for incident in db.forecasts_due(now)]


def forecast(db, now=NOW):
    """Makes the first forecast that is due."""
    return make_forecast(db, db.forecasts_due(now)[0], now)


def test_a_confirmed_slick_gets_a_forecast_and_a_criticality(db, weather):
    name = confirmed(db)
    assert db.incident_by_id(name)["priority_score"] is None and forecast(db)
    assert weather.asked == (SEEN, 168, NOW)
    frames = db.forecasts_for(name, areas=True)
    assert [frame["hours"] for frame in frames] == [*range(0, 72, 6), 72, 96, 120, 144, 168]
    first, day = frames[0], frames[4]
    assert (day["forecast_day"], day["horizon_week"]) == (1.0, 1)
    assert abs(first["centroid_lat"] - 43.60) < 0.02 and abs(first["centroid_lon"] - 51.05) < 0.02
    assert day["centroid_lon"] > first["centroid_lon"] + 0.05 and day["dispersion_radius_km"] > first["dispersion_radius_km"] > 0
    assert day["beached_fraction"] > 0.3 and day["active_fraction"] + day["beached_fraction"] == pytest.approx(1)
    assert day["possible_area"]["type"] == "MultiPolygon" and day["spread_area_km2"] > first["spread_area_km2"] == 9.0
    assert first["likely_area"] == first["possible_area"] == {"type": "MultiPolygon", "coordinates": [
        [[list(corner) for corner in OFF_AKTAU["coordinates"][0]]]]}            # the slick as the satellite saw it
    assert day["remaining_mass_tons"] is None and day["confidence"] is None

    incident = db.incident_by_id(name)
    factors = incident["priority_factors"]
    numbers = ("size", "distance", "coast_time", "place_time", "confidence")
    assert incident["priority_score"] == pytest.approx(sum(factors[key] for key in numbers) / 5, abs=0.1)
    assert factors["size"] == 42.4 and factors["confidence"] == 33 and factors["raised_by_size"] is False
    assert 0 < factors["hours_to_coast"] < 24 and incident["urgency_classification"] in ("high", "moderate")
    assert 4000 < incident["coastline_distance_m"] < 12000 and incident["in_protected_ecosystem_zone"] == 0
    assert incident["toxicity_score"] is None and incident["economic_impact_estimate_usd"] is None

    run = db.forecast_run(name)
    assert (run["starts_at"], run["made_at"], run["wind_run"]) == (SEEN, NOW, NOW - 6 * HOUR)
    assert run["wind_source"] == "NOAA GFS, run of 2026-12-28 06:00 UTC" and run["under_ice"] is False and run["problem"] is None
    assert run["shore"][0]["chance"]["24"] > 0.2 and run["settings"]["drift"]["runs"] == 20
    risks = {risk["asset_id"]: risk for risk in db.risk_scores(name)}
    aktau = risks["PORT_AKTAU"]
    place = next(place for place in run["places"] if place["id"] == "PORT_AKTAU")
    assert aktau["risk_score"] == place["chance"]["72"] * 100 and aktau["arrival_days"] == pytest.approx(place["first_hour"] / 24, abs=0.01)
    assert aktau["threat_level"] in ("CRITICAL", "HIGH") and 10 < aktau["distance_km"] < 17
    assert not any(asset.startswith("AREA_") for asset in risks)


def test_the_same_pieces_and_wind_give_the_same_forecast(db, weather):
    name = confirmed(db)
    forecast(db)
    before = [{**frame, "forecast_id": 0} for frame in db.forecasts_for(name, areas=True)]
    db.forget_forecast(name)
    assert forecast(db) and [{**frame, "forecast_id": 0} for frame in db.forecasts_for(name, areas=True)] == before


def test_a_correction_removes_the_forecast_at_once(db, weather):
    name = confirmed(db)
    forecast(db)
    (piece,) = db.patches_of_incident(name)
    review(db, piece["patch_id"], "reviewer-2", "not_oil", None, None, NOW)
    incident = db.incident_by_id(name)
    assert db.forecasts_for(name) == [] == db.risk_scores(name) and db.forecast_run(name) is None and due(db) == []
    assert incident["priority_score"] is None and incident["priority_factors"] is None and incident["coastline_distance_m"] is None
    review(db, piece["patch_id"], "reviewer-1", "oil", None, None, NOW)
    assert due(db) == [name]


def test_a_second_person_who_agrees_changes_nothing(db, weather):
    name = confirmed(db)
    forecast(db)
    before, frames, risks, run = (db.incident_by_id(name), db.forecasts_for(name), db.risk_scores(name), db.forecast_run(name))
    review(db, db.patches_of_incident(name)[0]["patch_id"], "reviewer-2", "oil", "the same", None, NOW + HOUR)
    after = db.incident_by_id(name)
    assert (after["confirmed_by"], after["confirmed_at"]) == ("reviewer-2", NOW + HOUR) and due(db) == []
    assert {**after, "confirmed_by": "reviewer-1", "confirmed_at": NOW} == before and before["priority_score"] > 0
    assert (db.forecasts_for(name), db.risk_scores(name), db.forecast_run(name)) == (frames, risks, run)


def test_another_piece_needs_another_forecast(db, weather):
    one, other = found(db, "A", *(dataclasses.replace(slick(score), outline=OPEN_SEA) for score in (90, 80)))
    name = review(db, one, "reviewer-1", "oil", None, None, NOW)["incident"]["incident_id"]
    forecast(db)
    assert db.forecast_run(name)["pieces"] == [one]
    review(db, other, "reviewer-1", "oil", None, name, NOW)
    assert due(db) == [name] and db.forecasts_for(name) == [] and db.incident_by_id(name)["priority_score"] is None
    forecast(db)
    assert db.forecast_run(name)["pieces"] == [one, other]
    review(db, other, "reviewer-1", "not_oil", None, None, NOW)
    assert due(db) == [name] and db.forecast_run(name) is None


def test_an_answer_during_the_calculation_wins(db, weather):
    name = confirmed(db)
    (piece,) = db.patches_of_incident(name)
    weather.before = lambda: review(db, piece["patch_id"], "reviewer-2", "not_oil", None, None, NOW)
    assert forecast(db)
    assert db.forecasts_for(name) == [] and db.incident_by_id(name)["priority_score"] is None and db.forecast_run(name) is None
    weather.before = lambda: review(db, piece["patch_id"], "reviewer-2", "oil", None, None, NOW)
    review(db, piece["patch_id"], "reviewer-1", "oil", None, None, NOW)
    forecast(db)
    assert db.forecast_run(name) is not None and due(db) == []           # the second person said the same


def test_it_is_made_again_with_a_newer_wind_while_the_slick_is_fresh(db, weather):
    name = confirmed(db)
    forecast(db)
    assert due(db, NOW + 4 * HOUR) == [] and due(db, NOW + 6 * HOUR) == [name]
    assert not forecast(db, NOW + 6 * HOUR) and db.forecast_run(name)["made_at"] == NOW         # NOAA is late
    weather.newest = NOW
    assert forecast(db, NOW + 6 * HOUR)
    assert db.forecast_run(name)["wind_run"] == NOW and len(db.forecasts_for(name)) == 17
    assert due(db, SEEN + 72 * HOUR) == [name] and due(db, SEEN + 72 * HOUR + timedelta(minutes=1)) == []


def test_an_old_slick_gets_one_forecast(db, weather):
    old = datetime(2026, 10, 11, 2, 43, tzinfo=timezone.utc)
    weather.newest = old + 160 * HOUR
    name = confirmed(db, captured=old)
    assert due(db) == [name] and forecast(db) and due(db) == []
    assert len(db.forecasts_for(name)) == 17


def test_the_newest_slick_without_a_forecast_comes_first(db, weather):
    first = confirmed(db, name="A", captured=NOW - 9 * HOUR)
    forecast(db)
    old, new = (confirmed(db, name=image, captured=NOW - hours * HOUR) for image, hours in (("B", 80), ("C", 5)))
    assert due(db, NOW + 6 * HOUR) == [new, old, first]


@pytest.mark.parametrize("answer", ["algae", "muddy_water"])
def test_algae_and_mud_get_no_forecast(db, weather, answer):
    confirmed(db, answer=answer)
    assert due(db) == []


def test_a_slick_away_from_our_sea_says_why(db, weather):
    name = confirmed(db, outline=STEPPE)
    assert forecast(db) and "more than 3 km from the sea" in db.forecast_run(name)["problem"]
    assert db.forecasts_for(name) == [] and db.incident_by_id(name)["priority_score"] is None
    assert due(db) == [] and due(db, NOW + 12 * HOUR) == []


def test_a_slick_before_the_archive_of_noaa_says_why(db, weather):
    old = confirmed(db, name="B", captured=NOW - timedelta(days=40))
    weather.problem = NoWind("NOAA has no wind up to 2019-01-08 06:00 UTC yet.")
    assert forecast(db) and "NOAA" in db.forecast_run(old)["problem"] and due(db) == []
    fresh = confirmed(db)
    with pytest.raises(NoWind):         # it is only late
        forecast(db)
    assert due(db) == [fresh]
    weather.problem = WeatherNotReady("NOAA's weather service did not answer")
    other = confirmed(db, name="C", captured=NOW - timedelta(days=40))
    db._run("UPDATE incidents SET status = 'withdrawn' WHERE incident_id = %s", (fresh,))
    with pytest.raises(WeatherNotReady):
        forecast(db)
    assert due(db) == [other]


def test_ice_on_the_way_is_noted(db, weather):
    name = confirmed(db, outline=OPEN_SEA)
    ice = weather.blows.ice.copy()
    ice[8:] = 0.5                       # from the second day on
    weather.blows = dataclasses.replace(weather.blows, ice=ice)
    forecast(db)
    assert db.forecast_run(name)["under_ice"] is True


def test_without_the_wind_the_last_forecast_stays(db, weather):
    name = confirmed(db)
    forecast(db)
    weather.problem = WeatherNotReady("NOAA's weather service answered HTTP 503")
    with pytest.raises(WeatherNotReady):
        forecast(db, NOW + 6 * HOUR)
    assert db.forecast_run(name)["made_at"] == NOW and len(db.forecasts_for(name)) == 17


def test_the_surest_piece_counts_and_other_types_do_not(db, weather):
    a, b, c = found(db, "A", *(dataclasses.replace(slick(score), outline=OPEN_SEA) for score in (90, 80, 70)))
    db.name_type(b, Kind("oil", "medium", ["x"]))
    db.name_type(c, Kind("algae", "high", ["x"]))
    name = review(db, a, "reviewer-1", "oil", None, None, NOW)["incident"]["incident_id"]
    for patch in (b, c):
        review(db, patch, "reviewer-1", "oil", None, name, NOW)
    forecast(db)
    assert db.incident_by_id(name)["priority_factors"]["confidence"] == 67


def test_only_the_pass_that_saw_most_of_it_is_the_start(db, weather):
    small = confirmed(db, outline=OPEN_SEA, name="A", captured=SEEN, area_km2=3)
    (other,) = found(db, "B", dataclasses.replace(slick(area_km2=12), outline=OFF_AKTAU), captured=SEEN - 5 * HOUR)
    db._run("UPDATE images SET platform = 'sentinel-2a' WHERE image_id = 'B'")
    review(db, other, "reviewer-1", "oil", None, small, NOW)
    forecast(db)
    assert db.forecast_run(small)["starts_at"] == SEEN - 5 * HOUR
    assert db.forecasts_for(small)[0]["centroid_lat"] == pytest.approx(43.60, abs=0.02)


def test_a_database_of_version_3_5_keeps_everything(database_url, monkeypatch, tmp_path):
    for file in sorted(db_module.MIGRATIONS.glob("*.sql"))[:5]:
        shutil.copy(file, tmp_path)
    db = Database(database_url)
    with monkeypatch.context() as old:
        old.setattr(db_module, "MIGRATIONS", tmp_path)
        assert db.migrate()[-1] == "005_types.sql"
    found(db, "A", slick())
    db._run("INSERT INTO incidents (incident_id, status, image_id, confirmed_by, confirmed_at, detected_at, pollution_type, size_km2) "
            "VALUES ('SLICK-20261228-1', 'confirmed', 'A', 'reviewer-1', %s, %s, 'oil_hydrocarbon', 4.5)", (NOW, SEEN))
    before = db._one("SELECT * FROM incidents")
    assert db.migrate() == ["006_forecast.sql"]
    assert db._one("SELECT * FROM incidents") == {**before, "priority_factors": None} and due(db) == ["SLICK-20261228-1"]
    db.close()
