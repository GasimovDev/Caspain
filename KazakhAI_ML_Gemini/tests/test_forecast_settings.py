"""Tests for the check of the numbers that a person may change."""
import copy

import pytest

from src.forecasting.settings import SETTINGS, checked


def changed(**values):
    settings = copy.deepcopy(SETTINGS)
    for name, value in values.items():
        group, key = name.split("__")
        settings[group][key] = value
    return settings


def test_the_settings_of_the_repository_are_right():
    assert checked(SETTINGS) == SETTINGS


@pytest.mark.parametrize("wrong, says", [
    ({"drift__step_minutes": 50}, "step_minutes"), ({"drift__step_minutes": 0}, "step_minutes"), ({"drift__step_minutes": 7.5}, "step_minutes"),
    ({"drift__runs": 1}, "runs"), ({"drift__particles": 0}, "particles"),
    ({"criticality__full_hours": 60}, "full_hours"),
    ({"criticality__weights": {"size": 0, "distance": 0, "coast_time": 0, "place_time": 0, "confidence": 0}}, "weights"),
    ({"criticality__weights": {"size": 1}}, "weights")])
def test_a_number_that_breaks_the_forecast_is_refused_with_its_name(wrong, says):
    with pytest.raises(ValueError, match=f"settings.json.*{says}"):
        checked(changed(**wrong))
