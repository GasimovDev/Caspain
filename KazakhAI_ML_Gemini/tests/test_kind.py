from datetime import datetime, timezone

import pytest

from src.detection.kind import NETWORK_AGREES, NETWORK_DOUBTS, RADAR_ONLY, MapView, PhotoView, likely_type

WHEN = datetime(2026, 7, 13, 7, 26, tzinfo=timezone.utc)


def photo(seen=0.9, **shares):
    return PhotoView(WHEN, seen, shares)


def sea_map(seen=0.9, chlorophyll=(2.0, 1.0), mud=(1.5, 1.1), temp=None, **shares):
    return MapView(WHEN, seen, shares, *chlorophyll, *mud, temp)


def test_radar_alone_is_a_weak_sign_of_oil():
    kind = likely_type("radar")
    assert (kind.type, kind.confidence, kind.reasons) == ("oil", "low", [RADAR_ONLY])


def test_the_opinion_of_the_radar_network_is_a_reason_but_no_proof():
    """Of 30 Caspian finds that it confirmed only 6 looked like oil, and it doubted most of the spill of August 2025."""
    kind = likely_type("radar", network=True)
    assert (kind.type, kind.confidence, kind.reasons) == ("oil", "low", [RADAR_ONLY, NETWORK_AGREES])
    kind = likely_type("radar", network=False)
    assert (kind.type, kind.confidence, kind.reasons) == ("oil", "low", [RADAR_ONLY, NETWORK_DOUBTS])


def test_the_radar_network_does_not_overrule_a_photo():
    assert likely_type("radar", photo(algae=0.6), network=True).type == "algae"
    assert likely_type("radar", photo(oil=0.8), network=False).confidence == "high"
    mud = likely_type("radar", photo(muddy_water=0.9), network=True)
    assert (mud.type, mud.confidence) == ("oil", "low")


@pytest.mark.parametrize("source, seen, expected", [
    ("radar", photo(oil=0.7, water=0.3), ("oil", "high")),
    ("photo", photo(oil=0.7, water=0.3), ("oil", "medium")),
    ("radar", photo(algae=0.6), ("algae", "medium")),
    ("radar", photo(muddy_water=0.9), ("oil", "low")),                      # mud does not make the sea smooth
    ("map", photo(muddy_water=0.9), ("muddy_water", "medium")),
    ("radar", photo(oil=0.4, algae=0.3, water=0.3), ("oil", "low")),        # nothing covers most of it
    ("radar", photo(seen=0.2, algae=0.9), ("oil", "low")),                  # mostly under clouds
    ("photo", photo(water=1.0), ("unknown", None))])
def test_a_photo_names_the_type(source, seen, expected):
    kind = likely_type(source, seen)
    assert (kind.type, kind.confidence) == expected


@pytest.mark.parametrize("source, shares, expected", [
    ("map", {"algae": 0.9}, ("algae", "medium")), ("map", {"muddy_water": 1.0}, ("muddy_water", "medium")),
    ("radar", {"algae": 0.9}, ("algae", "medium")), ("radar", {"muddy_water": 0.9}, ("oil", "low")),
    ("radar", {}, ("oil", "low"))])
def test_a_map_names_the_type(source, shares, expected):
    kind = likely_type(source, None, sea_map(**shares))
    assert (kind.type, kind.confidence) == expected


def test_two_that_agree_make_it_sure():
    kind = likely_type("map", photo(algae=0.8), sea_map(algae=0.9, chlorophyll=(31.0, 6.2), temp=26.4))
    assert (kind.type, kind.confidence) == ("algae", "high")
    assert kind.reasons == ["The colour photo of 13 July, 07:26 UTC shows algae on 80% of this place.",
                            "Chlorophyll here is 6.2 times higher than normal for July (31 mg/m3).", "The water is 26 °C."]


def test_mud_never_hides_a_slick():
    """Expected: beside the fields in the north, where the water is always brown, a dark place on radar stays "oil"."""
    brown = photo(muddy_water=0.95)
    for colour_map in (None, sea_map(), sea_map(muddy_water=1.0, mud=(30.0, 4.0))):
        kind = likely_type("radar", brown, colour_map)
        assert (kind.type, kind.confidence) == ("oil", "low")
        assert "Mud does not make the sea smooth, so it does not explain the dark place." in kind.reasons
    kind = likely_type("radar", photo(oil=0.8), sea_map(muddy_water=1.0))
    assert (kind.type, kind.confidence) == ("oil", "high")


def test_clean_water_on_the_photo_makes_algae_less_sure():
    kind = likely_type("map", photo(water=0.95), sea_map(algae=0.9, chlorophyll=(9.0, 3.0)))
    assert (kind.type, kind.confidence) == ("algae", "low")
    assert "The colour photo of 13 July, 07:26 UTC shows clean water here." in kind.reasons


@pytest.mark.parametrize("source", ["radar", "photo", "map"])
def test_two_that_disagree_make_it_unknown(source):
    kind = likely_type(source, photo(oil=0.8), sea_map(algae=0.9))
    assert (kind.type, kind.confidence) == ("unknown", None)
    assert "do not agree" in kind.reasons[-1]


@pytest.mark.parametrize("source", ["radar", "map"])
def test_algae_in_muddy_water_are_algae(source):
    """The mouth of the Volga is always muddy. A photo shows that, and only the map measures the chlorophyll in it."""
    kind = likely_type(source, photo(muddy_water=0.96), sea_map(algae=0.9, chlorophyll=(22.0, 3.8)))
    assert (kind.type, kind.confidence) == ("algae", "medium")
    assert kind.reasons[-1] == "Algae grow in muddy water too, so the photo and the map can both be right."


def test_clean_water_and_normal_values_are_told_too():
    kind = likely_type("radar", photo(water=0.95), sea_map())
    assert (kind.type, kind.confidence) == ("oil", "low")
    assert kind.reasons[1:] == ["The colour photo of 13 July, 07:26 UTC shows clean water here.",
                                "Chlorophyll here is normal for July (2 mg/m3).", "Mud here is normal for July (1.5 g/m3)."]


def test_a_map_under_clouds_says_nothing():
    assert likely_type("radar", None, sea_map(seen=0.1, algae=1.0)).reasons == [RADAR_ONLY]
