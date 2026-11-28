"""Decodage des messages ADS-B (DF17/DF18, 112 bits).

Champs extraits : adresse OACI, indicatif (TC 1-4), altitude barometrique et
position CPR (TC 9-18), vitesse sol / route / taux vertical (TC 19).
Le decodage de position est "local" : la position de la station sert de
reference, ce qui suffit a moins de ~300 km et ne demande qu'un seul message.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from satrx.adsb.crc import is_valid

_CALLSIGN_CHARS = "#ABCDEFGHIJKLMNOPQRSTUVWXYZ##### ###############0123456789######"
_NZ = 15  # nombre de zones de latitude CPR


@dataclass(frozen=True)
class AdsbMessage:
    icao: str
    downlink_format: int
    type_code: int
    callsign: Optional[str] = None
    altitude_ft: Optional[int] = None
    cpr_odd: Optional[bool] = None
    cpr_lat: Optional[float] = None  # fraction [0, 1[
    cpr_lon: Optional[float] = None
    speed_kt: Optional[float] = None
    track_deg: Optional[float] = None
    vertical_rate_fpm: Optional[int] = None


def _bits(msg: bytes, start: int, length: int) -> int:
    """Extrait `length` bits a partir du bit `start` (1 = premier bit, comme dans la norme)."""
    value = int.from_bytes(msg, "big")
    total = len(msg) * 8
    return (value >> (total - (start - 1) - length)) & ((1 << length) - 1)


def downlink_format(msg: bytes) -> int:
    return _bits(msg, 1, 5)


def parse(msg: bytes) -> Optional[AdsbMessage]:
    """AdsbMessage pour un DF17/DF18 au CRC correct, sinon None."""
    if len(msg) != 14:
        return None
    df = downlink_format(msg)
    if df not in (17, 18) or not is_valid(msg):
        return None
    icao = f"{_bits(msg, 9, 24):06X}"
    tc = _bits(msg, 33, 5)

    if 1 <= tc <= 4:
        chars = "".join(_CALLSIGN_CHARS[_bits(msg, 41 + 6 * i, 6)] for i in range(8))
        return AdsbMessage(icao, df, tc, callsign=chars.replace("#", "").strip() or None)

    if 9 <= tc <= 18:
        return AdsbMessage(
            icao, df, tc,
            altitude_ft=_altitude(_bits(msg, 41, 12)),
            cpr_odd=bool(_bits(msg, 54, 1)),
            cpr_lat=_bits(msg, 55, 17) / 131072.0,
            cpr_lon=_bits(msg, 72, 17) / 131072.0,
        )

    if tc == 19:
        subtype = _bits(msg, 38, 3)
        vr_sign, vr = _bits(msg, 69, 1), _bits(msg, 70, 9)
        vrate = None if vr == 0 else (-1 if vr_sign else 1) * (vr - 1) * 64
        if subtype in (1, 2):
            factor = 4 if subtype == 2 else 1
            ew_sign, ew = _bits(msg, 46, 1), _bits(msg, 47, 10)
            ns_sign, ns = _bits(msg, 57, 1), _bits(msg, 58, 10)
            if ew == 0 or ns == 0:
                return AdsbMessage(icao, df, tc, vertical_rate_fpm=vrate)
            v_ew = (-1 if ew_sign else 1) * (ew - 1) * factor
            v_ns = (-1 if ns_sign else 1) * (ns - 1) * factor
            speed = math.hypot(v_ew, v_ns)
            track = math.degrees(math.atan2(v_ew, v_ns)) % 360.0
            return AdsbMessage(icao, df, tc, speed_kt=speed, track_deg=track, vertical_rate_fpm=vrate)
        return AdsbMessage(icao, df, tc, vertical_rate_fpm=vrate)

    return AdsbMessage(icao, df, tc)


def _altitude(code: int) -> Optional[int]:
    """Altitude 12 bits avec bit Q ; codage Gillham (Q=0) non gere."""
    if code == 0 or not code & 0x10:
        return None
    n = ((code >> 5) << 4) | (code & 0xF)
    return n * 25 - 1000


def _nl(lat: float) -> int:
    """Nombre de zones de longitude a une latitude donnee (norme DO-260)."""
    if abs(lat) >= 87.0:
        return 1 if abs(lat) > 87.0 else 2
    if lat == 0.0:
        return 59
    a = 1.0 - math.cos(math.pi / (2.0 * _NZ))
    b = math.cos(math.pi / 180.0 * abs(lat)) ** 2
    return int(math.floor(2.0 * math.pi / math.acos(1.0 - a / b)))


def local_position(cpr_odd: bool, cpr_lat: float, cpr_lon: float,
                   ref_lat: float, ref_lon: float) -> tuple[float, float]:
    """Position (lat, lon) a partir d'un seul message CPR et d'une reference proche (< ~300 km)."""
    i = 1 if cpr_odd else 0
    dlat = 360.0 / (4 * _NZ - i)
    j = math.floor(ref_lat / dlat) + math.floor(0.5 + (ref_lat % dlat) / dlat - cpr_lat)
    lat = dlat * (j + cpr_lat)
    dlon = 360.0 / max(_nl(lat) - i, 1)
    m = math.floor(ref_lon / dlon) + math.floor(0.5 + (ref_lon % dlon) / dlon - cpr_lon)
    lon = dlon * (m + cpr_lon)
    return lat, lon
