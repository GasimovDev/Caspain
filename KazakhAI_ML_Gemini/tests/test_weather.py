import io, json, threading
from fastapi.testclient import TestClient
from src.ingestion import weather_ingest as w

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

def test_failed_stations_store_nothing(db, monkeypatch):
    monkeypatch.setattr(w, "_fetch_station", lambda lat, lon, timeout=15: None)
    result = w.ingest_weather(db)
    assert (result["status"], result["stations"], len(result["failed"])) == ("error", 0, 6)
    assert db.stats()["weather_records"] == 0

def test_api_can_read_while_weather_is_slow(db, monkeypatch):
    finished = []
    def fetch(lat, lon, timeout=15):
        t = threading.Thread(target=db.stats)
        t.start()
        t.join(timeout=0.5)
        finished.append(not t.is_alive())
    monkeypatch.setattr(w, "_fetch_station", fetch)
    w.ingest_weather(db)
    assert finished == [True] * 6

def test_startup_does_not_wait_for_weather(database_url, monkeypatch):
    import api.app as app_module
    threads = []
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(app_module, "_db", None)
    monkeypatch.setattr(w, "_fetch_station", lambda lat, lon, timeout=15:
                        threads.append(threading.current_thread().name))
    with TestClient(app_module.app) as c:
        assert c.get("/api/v1/health").status_code == 200
    assert set(threads) <= {"caspian-scheduler"}
