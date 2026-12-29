import pytest

GET_ROUTES = ["/", "/api/v1", "/api/v1/health", "/api/v1/incidents",
    "/api/v1/incidents/index", "/api/v1/energy-impact", "/api/v1/oil-gas/risk",
    "/api/v1/assets", "/api/v1/stats", "/api/v1/trends", "/api/v1/trends/sea-level",
    "/api/v1/images", "/api/v1/satellites", "/api/v1/anomalies", "/api/v1/timeline", "/api/v1/weather", "/api/v1/heatmap/grid"]

@pytest.mark.parametrize("path", GET_ROUTES)
def test_documented_route_answers(client, path):
    assert client.get(path).status_code == 200
