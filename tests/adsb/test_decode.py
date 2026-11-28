import pytest

from satrx.adsb.crc import is_valid, remainder
from satrx.adsb.decode import local_position, parse

# Messages de reference de "The 1090 MHz Riddle" (J. Sun) / pyModeS.
IDENT = bytes.fromhex("8D4840D6202CC371C32CE0576098")
POS_EVEN = bytes.fromhex("8D40621D58C382D690C8AC2863A7")
POS_ODD = bytes.fromhex("8D40621D58C386435CC412692AD6")
VELOCITY = bytes.fromhex("8D485020994409940838175B284F")


def test_crc_message_intact_et_altere() -> None:
    for msg in (IDENT, POS_EVEN, POS_ODD, VELOCITY):
        assert remainder(msg) == 0
    corrupted = bytearray(IDENT)
    corrupted[5] ^= 0x10
    assert not is_valid(bytes(corrupted))
    assert parse(bytes(corrupted)) is None


def test_indicatif() -> None:
    m = parse(IDENT)
    assert m is not None and m.icao == "4840D6" and m.type_code == 4
    assert m.callsign == "KLM1023"


def test_position_et_altitude() -> None:
    even, odd = parse(POS_EVEN), parse(POS_ODD)
    assert even is not None and odd is not None
    assert even.icao == "40621D" and even.altitude_ft == 38000
    assert even.cpr_odd is False and odd.cpr_odd is True
    lat, lon = local_position(even.cpr_odd, even.cpr_lat, even.cpr_lon, 52.258, 3.918)
    assert lat == pytest.approx(52.25720, abs=1e-4)
    assert lon == pytest.approx(3.91937, abs=1e-4)
    lat, lon = local_position(odd.cpr_odd, odd.cpr_lat, odd.cpr_lon, 52.258, 3.918)
    assert lat == pytest.approx(52.2657, abs=2e-3)


def test_vitesse() -> None:
    m = parse(VELOCITY)
    assert m is not None and m.icao == "485020"
    assert m.speed_kt == pytest.approx(159.20, abs=0.05)
    assert m.track_deg == pytest.approx(182.88, abs=0.05)
    assert m.vertical_rate_fpm == -832


def test_message_court_ou_autre_format_ignore() -> None:
    assert parse(bytes.fromhex("5D4840D6202CC3")) is None  # 56 bits
    assert parse(bytes(14)) is None
