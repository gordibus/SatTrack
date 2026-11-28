import pytest

from satrx.adsb.decode import parse
from satrx.adsb.tracker import AircraftTracker, look_angles


def test_angles_de_vue() -> None:
    # Point a 10 km d'altitude a la verticale : hauteur 90 deg, distance 10 km.
    _az, el, rng = look_angles(48.9, 2.5, 0.0, 48.9, 2.5, 10_000.0)
    assert el == pytest.approx(90.0, abs=0.01) and rng == pytest.approx(10.0, abs=0.01)
    # Point plein nord au niveau du sol a ~111 km : azimut 0, legerement sous l'horizon.
    az, el, rng = look_angles(48.0, 2.5, 0.0, 49.0, 2.5, 0.0)
    assert min(az, 360.0 - az) == pytest.approx(0.0, abs=0.01) and el < 0 and rng == pytest.approx(111.2, abs=0.5)


def test_suivi_d_un_avion() -> None:
    t = AircraftTracker(52.258, 3.918, 0.0)
    t.update(parse(bytes.fromhex("8D40621D58C382D690C8AC2863A7")), now=100.0)
    ac = t.aircraft["40621D"]
    assert ac.altitude_ft == 38000
    assert ac.lat == pytest.approx(52.2572, abs=1e-3) and ac.lon == pytest.approx(3.9194, abs=1e-3)
    assert ac.range_km is not None and ac.range_km < 15 and ac.elevation_deg > 40
    t.prune(now=100.0 + 61)
    assert t.aircraft == {}
