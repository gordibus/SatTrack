from datetime import datetime, timezone

from satrx.gnss.sky import parse_gps_tle, sky

TLE = """GPS BIIR-2  (PRN 13)
1 24876U 97035A   26329.50000000  .00000050  00000+0  00000+0 0  9990
2 24876  55.9000 110.0000 0080000  55.0000 305.0000  2.00560000215000
GPS BIIF-3  (PRN 24)
1 38833U 12053A   26329.50000000 -.00000040  00000+0  00000+0 0  9991
2 38833  53.5000 230.0000 0150000  60.0000 300.0000  2.00570000103000
LIGNE ORPHELINE
"""


def test_parse_keeps_the_prn_of_each_satellite() -> None:
    tles = parse_gps_tle(TLE)
    assert set(tles) == {13, 24}
    assert tles[13][0] == "GPS BIIR-2  (PRN 13)" and tles[13][1].startswith("1 24876")


def test_sky_gives_plausible_positions_and_dopplers() -> None:
    sats = sky(parse_gps_tle(TLE), 48.93, 2.5, 50.0, datetime(2026, 11, 26, 16, 0, tzinfo=timezone.utc))
    assert [s.prn for s in sats] == [13, 24]
    for s in sats:
        assert -90 <= s.elevation_deg <= 90 and 0 <= s.azimuth_deg < 360
        assert abs(s.doppler_hz) < 5500  # un satellite GPS ne depasse jamais ~5 kHz de Doppler sur L1
