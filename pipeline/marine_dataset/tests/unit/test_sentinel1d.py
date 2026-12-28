from marine_dataset.sources.sentinel1 import Sentinel1Query


def test_newest_satellite_can_be_searched() -> None:
    query = Sentinel1Query(
        bbox=(49.0, 40.0, 53.0, 47.0),
        start="2026-12-01T00:00:00Z",
        end="2026-12-02T00:00:00Z",
        platform="sentinel-1d",
    )
    assert "sentinel-1d" in str(query.to_stac_body())
