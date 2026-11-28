import pytest

from satrx.radio.airband import channel_to_hz, suggest

CDG = (49.0097, 2.5479)


@pytest.mark.parametrize("name,hz", [
    ("119.255", 119_250_000), ("121.610", 121_608_333), ("121.840", 121_841_667),
    ("127.130", 127_125_000), ("118.000", 118_000_000), ("118.025", 118_025_000),
])
def test_channel_names_to_real_frequency(name, hz):
    assert channel_to_hz(name) == hz


def test_invalid_channel_name():
    with pytest.raises(ValueError):
        channel_to_hz("119.270")


def _suggest(alt, vr, spd, dlat):
    return suggest(alt, vr, spd, CDG[0] + dlat, CDG[1], *CDG, airport="CDG")


def test_phase_on_ground():
    assert _suggest(0, 0, 15, 0).roles[0] == "sol"


def test_phase_final_approach_goes_to_tower():
    s = _suggest(1500, -700, 140, 0.05)
    assert s.roles[0] == "tour" and s.phase == "Atterrissage"


def test_phase_descent_goes_to_arrivals():
    s = _suggest(6400, -1000, 220, 0.3)
    assert s.roles == ("app_arr", "tour")
    assert "km de CDG" in s.reason


def test_phase_cruise_goes_to_en_route_control():
    assert _suggest(35000, 0, 450, 0).roles == ("en_route",)
