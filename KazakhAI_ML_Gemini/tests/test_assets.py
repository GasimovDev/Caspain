"""Tests for the list of ports, terminals, platforms and water intakes."""

import pytest

from src.infrastructure.assets import build_asset_catalog, haversine_km


def test_the_old_ids_stay_where_the_place_stays():
    ids = {asset["asset_id"] for asset in build_asset_catalog()}
    assert {"PLAT_KASHAGAN", "PLAT_NEET_DASHLARI", "PLAT_ARAL_CHIENG", "PLAT_CHIRAG", "PLAT_SHAH_DENIZ", "PLAT_GGS", "PLAT_SANGACHAL",
            "PORT_AKTAU", "PORT_KURYK", "PORT_BAKU", "PORT_TURKMENBASHI", "PORT_KAZANKA", "COOL_AKTAU_POWER"} <= ids


@pytest.mark.parametrize("asset_id, latitude, longitude", [
    ("PLAT_NEET_DASHLARI", 40.25, 50.84), ("PORT_KURYK", 43.168, 51.442), ("PLAT_KASHAGAN", 46.438, 52.269), ("PORT_AKTAU", 43.60, 51.22)])
def test_known_positions(asset_id, latitude, longitude):
    asset = next(asset for asset in build_asset_catalog() if asset["asset_id"] == asset_id)
    assert haversine_km(latitude, longitude, asset["coordinates_lat"], asset["coordinates_lon"]) < 2


def test_each_asset_has_a_source_and_no_invented_value():
    for asset in build_asset_catalog():
        assert asset["source"].startswith(("OpenStreetMap", "read from Sentinel-1")) and asset["replacement_value_usd"] is None


def test_protected_areas_are_not_assets():
    assert {asset["category"] for asset in build_asset_catalog()} == {"platform", "terminal", "port", "water_intake"}
