"""Suivi des avions recus : etat par adresse OACI et position vue depuis la station."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Optional

from satrx.adsb.decode import AdsbMessage, local_position

_WGS84_A = 6378137.0
_WGS84_E2 = 6.69437999014e-3
_FT = 0.3048
MAX_RANGE_KM = 450.0  # au-dela, une position decodee localement est suspecte


def _ecef(lat: float, lon: float, h_m: float) -> tuple[float, float, float]:
    la, lo = math.radians(lat), math.radians(lon)
    n = _WGS84_A / math.sqrt(1.0 - _WGS84_E2 * math.sin(la) ** 2)
    return ((n + h_m) * math.cos(la) * math.cos(lo),
            (n + h_m) * math.cos(la) * math.sin(lo),
            (n * (1.0 - _WGS84_E2) + h_m) * math.sin(la))


def look_angles(st_lat: float, st_lon: float, st_h_m: float,
                lat: float, lon: float, h_m: float) -> tuple[float, float, float]:
    """(azimut deg, hauteur deg, distance km) d'un point vu depuis la station."""
    x0, y0, z0 = _ecef(st_lat, st_lon, st_h_m)
    x1, y1, z1 = _ecef(lat, lon, h_m)
    dx, dy, dz = x1 - x0, y1 - y0, z1 - z0
    la, lo = math.radians(st_lat), math.radians(st_lon)
    east = -math.sin(lo) * dx + math.cos(lo) * dy
    north = -math.sin(la) * math.cos(lo) * dx - math.sin(la) * math.sin(lo) * dy + math.cos(la) * dz
    up = math.cos(la) * math.cos(lo) * dx + math.cos(la) * math.sin(lo) * dy + math.sin(la) * dz
    dist = math.sqrt(east ** 2 + north ** 2 + up ** 2)
    az = math.degrees(math.atan2(east, north)) % 360.0
    el = math.degrees(math.asin(up / dist)) if dist > 0 else 90.0
    return az, el, dist / 1000.0


@dataclass
class Aircraft:
    icao: str
    first_seen: float
    last_seen: float
    messages: int = 0
    callsign: Optional[str] = None
    altitude_ft: Optional[int] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    position_time: Optional[float] = None
    speed_kt: Optional[float] = None
    track_deg: Optional[float] = None
    vertical_rate_fpm: Optional[int] = None
    azimuth_deg: Optional[float] = None
    elevation_deg: Optional[float] = None
    range_km: Optional[float] = None
    trail: list[tuple[float, float]] = field(default_factory=list)  # (lat, lon) recents


class AircraftTracker:
    def __init__(self, lat: float, lon: float, elevation_m: float, timeout_s: float = 60.0) -> None:
        self.lat, self.lon, self.elevation_m = lat, lon, elevation_m
        self.timeout_s = timeout_s
        self.aircraft: dict[str, Aircraft] = {}
        self.total_messages = 0

    def update(self, msg: AdsbMessage, now: Optional[float] = None) -> Aircraft:
        now = time.time() if now is None else now
        ac = self.aircraft.get(msg.icao)
        if ac is None:
            ac = self.aircraft[msg.icao] = Aircraft(msg.icao, first_seen=now, last_seen=now)
        ac.last_seen = now
        ac.messages += 1
        self.total_messages += 1
        if msg.callsign:
            ac.callsign = msg.callsign
        if msg.speed_kt is not None:
            ac.speed_kt, ac.track_deg = msg.speed_kt, msg.track_deg
        if msg.vertical_rate_fpm is not None:
            ac.vertical_rate_fpm = msg.vertical_rate_fpm
        if msg.altitude_ft is not None:
            ac.altitude_ft = msg.altitude_ft
        if msg.cpr_lat is not None and msg.cpr_lon is not None and msg.cpr_odd is not None:
            # Reference : derniere position connue de l'avion, sinon la station.
            ref = (ac.lat, ac.lon) if ac.lat is not None and ac.lon is not None else (self.lat, self.lon)
            lat, lon = local_position(msg.cpr_odd, msg.cpr_lat, msg.cpr_lon, *ref)
            h_m = (ac.altitude_ft or 0) * _FT
            az, el, rng = look_angles(self.lat, self.lon, self.elevation_m, lat, lon, h_m)
            if rng <= MAX_RANGE_KM:
                ac.lat, ac.lon, ac.position_time = lat, lon, now
                ac.azimuth_deg, ac.elevation_deg, ac.range_km = az, el, rng
                ac.trail.append((round(lat, 5), round(lon, 5)))
                del ac.trail[:-40]
        return ac

    def prune(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        for icao in [k for k, a in self.aircraft.items() if now - a.last_seen > self.timeout_s]:
            del self.aircraft[icao]
