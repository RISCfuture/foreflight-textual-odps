"""Extracting published minimum climb gradients from TAKEOFF MINIMUMS text."""

from odp_kml.minimums import ClimbGradient, parse_takeoff_minimums, speed_limits_for


def test_parses_takeoff_minimum_climb_gradients():
    text = (
        "Rwys 11, 29, NA - ATC. Rwy 15, std. with a min. climb of 320 ft per NM to "
        "9100 or 2500-3 for VCOA.\nRwys 4, 35, 300-1 or std. with a min. climb of "
        "352 ft per NM until passing 9100.\nRwy22, std. with a min. climb of 250 ft "
        "per NM.\nRwy 31, std with a min. climb of 285 ft per NM to 3000.\nSea Lane "
        "14, std. with a min. climb of 849 ft per NM to 2200 or 3900-3 for VCOA.\nRwy "
        "6 and Helipads C, H1, std. with a min. climb of 400 ft per NM to 1000."
    )

    assert parse_takeoff_minimums(text) == {
        "15": ClimbGradient(320.0, 9100),
        "4": ClimbGradient(352.0, 9100),
        "35": ClimbGradient(352.0, 9100),
        "22": ClimbGradient(250.0),
        "31": ClimbGradient(285.0, 3000),
        "14W": ClimbGradient(849.0, 2200),
        "HELIPAD C": ClimbGradient(400.0, 1000),
        "HELIPAD H1": ClimbGradient(400.0, 1000),
    }


def test_speed_limit_binds_the_runways_its_line_names_or_else_every_runway():
    text = (
        "Rwy 10, std. with a min. climb of 400 ft per NM to 4500, do not exceed "
        "210 KIAS until intercepting the ENI R-073.\nRwy 28, NA-Rapidly rising terrain."
    )

    assert speed_limits_for(text, ("10",)) == [text.splitlines()[0]]
    assert speed_limits_for(text, ("28",)) == []
    assert speed_limits_for(text, ()) == [text.splitlines()[0]]
    assert speed_limits_for(f"{text}\nNOTE: maximum 180K for VCOA.", ("10",)) == [
        text.splitlines()[0],
        "NOTE: maximum 180K for VCOA.",
    ]
