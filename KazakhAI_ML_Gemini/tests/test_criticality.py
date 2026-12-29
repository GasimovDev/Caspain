"""Tests for the criticality, with the examples of the plan for step 5."""

import pytest

from src.forecasting.criticality import criticality
from src.forecasting.settings import SETTINGS


@pytest.mark.parametrize("size, km, coast, place, confidence, score, band, raised", [
    (49, 90, None, None, "medium", 60, "high", True),          # the spill of August 2025: 35 without the rule for large slicks
    (17, 7, 42, None, "medium", 52, "moderate", False),        # the find near Baku of 28 December 2026
    (49, 3, 6, 6, "medium", 89, "critical", False),            # invented: off Aktau, wind towards the land
    (49, 3, 14, None, "medium", 69, "high", False),            # the same with wind towards the sea
    (0.2, 100, None, None, "low", 8, "low", False),
    (80, 0, 0, 0, "high", 100, "critical", False),
])
def test_examples(size, km, coast, place, confidence, score, band, raised):
    result = criticality(size, km, coast, place, confidence)
    assert (round(result.score), result.band, result.raised_by_size) == (score, band, raised)


def test_the_five_numbers():
    result = criticality(12.5, 25, 18, 90, "high")
    assert result.factors == {"size": 50, "distance": 75, "coast_time": 75, "place_time": 0, "confidence": 100}
    assert result.score == 60 and result.band == "high"


def test_nothing_goes_below_0_or_above_100():
    result = criticality(500, 250, 150, 168, "high")
    assert result.factors == {"size": 100, "distance": 0, "coast_time": 0, "place_time": 0, "confidence": 100}


def test_an_unknown_confidence_counts_as_low():
    assert criticality(1, 10, None, None, None).factors["confidence"] == 33


@pytest.mark.parametrize("size, score, band, raised", [(24.9, 21, "low", False), (25, 60, "high", True)])
def test_a_large_slick_is_always_high(size, score, band, raised):
    result = criticality(size, 100, None, None, "low")
    assert (round(result.score), result.band, result.raised_by_size) == (score, band, raised)


def test_the_weights_come_from_the_settings():
    only_size = {**SETTINGS["criticality"], "weights": {"size": 2, "distance": 0, "coast_time": 0, "place_time": 0, "confidence": 0}}
    assert criticality(12.5, 5, 1, 1, "high", only_size).score == 50
