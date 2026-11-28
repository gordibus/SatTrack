from datetime import datetime, timezone

from skyfield.api import load

from satrx.tracking.orbit import orbit_class, pointing_at, revolutions_per_day
from satrx.tracking.station import GroundStation
from satrx.tracking.tle import load_satellite

ISS_LINE1 = "1 25544U 98067A   24079.54791667  .00016717  00000-0  30289-3 0  9993"
ISS_LINE2 = "2 25544  51.6416 247.4627 0006703 130.5360 325.0288 15.49560686447896"
# ES'HAIL 2 (QO-100), geostationnaire a 25.9 deg E, TLE fige.
QO100_LINE1 = "1 43700U 18090A   26292.29193291  .00000147  00000+0  00000+0 0  9999"
QO100_LINE2 = "2 43700   0.0117 224.9172 0001141 353.4969 300.2806  1.00269669 28927"

AULNAY = GroundStation(name="Aulnay", latitude_deg=48.9333, longitude_deg=2.5, elevation_m=50.0)


def test_iss_est_defilante() -> None:
    iss = load_satellite("ISS (ZARYA)", ISS_LINE1, ISS_LINE2)
    assert 15.0 < revolutions_per_day(iss) < 16.0
    assert orbit_class(iss) == "defilant"


def test_qo100_est_geostationnaire() -> None:
    qo = load_satellite("ES'HAIL 2", QO100_LINE1, QO100_LINE2)
    assert abs(revolutions_per_day(qo) - 1.0027) < 0.001
    assert orbit_class(qo) == "geostationnaire"


def test_pointage_qo100_depuis_la_region_parisienne() -> None:
    qo = load_satellite("ES'HAIL 2", QO100_LINE1, QO100_LINE2)
    ts = load.timescale()
    t1 = ts.from_datetime(datetime(2026, 10, 19, 12, 0, tzinfo=timezone.utc))
    t2 = ts.from_datetime(datetime(2026, 10, 19, 18, 0, tzinfo=timezone.utc))
    az1, el1 = pointing_at(qo, AULNAY, t1)
    az2, el2 = pointing_at(qo, AULNAY, t2)
    # 25.9 deg E vu de Paris : un peu a l'est du sud, ~32 deg de hauteur, quasi immobile.
    assert 150.0 < az1 < 165.0
    assert 28.0 < el1 < 36.0
    assert abs(az2 - az1) < 0.5 and abs(el2 - el1) < 0.5
