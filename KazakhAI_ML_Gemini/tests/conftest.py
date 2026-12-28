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
