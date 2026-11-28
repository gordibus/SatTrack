"""Satellites GPS au-dessus de la station : hauteur, azimut et Doppler prevu sur L1."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from skyfield.api import EarthSatellite, load, wgs84

from satrx.gnss.acquire import L1_HZ

TLE_URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP=gps-ops&FORMAT=tle"
_C = 299_792_458.0


@dataclass(frozen=True)
class SkySatellite:
    prn: int
    name: str
    elevation_deg: float
    azimuth_deg: float
    doppler_hz: float  # positif quand le satellite se rapproche


def parse_gps_tle(text: str) -> dict[int, tuple[str, str, str]]:
    """Fichier TLE CelesTrak du groupe gps-ops -> {PRN: (nom, ligne 1, ligne 2)}."""
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    out: dict[int, tuple[str, str, str]] = {}
    for i in range(0, len(lines) - 2, 3):
        m = re.search(r"PRN\s*(\d+)", lines[i])
        if m and lines[i + 1].startswith("1 ") and lines[i + 2].startswith("2 "):
            out[int(m.group(1))] = (lines[i].strip(), lines[i + 1], lines[i + 2])
    return out


def sky(tles: dict[int, tuple[str, str, str]], latitude_deg: float, longitude_deg: float, elevation_m: float,
        when: datetime | None = None) -> list[SkySatellite]:
    """Position de chaque satellite GPS vu de la station (y compris sous l'horizon)."""
    when = when or datetime.now(timezone.utc)
    ts = load.timescale()
    topo = wgs84.latlon(latitude_deg, longitude_deg, elevation_m=elevation_m)
    t0, t1 = ts.from_datetime(when - timedelta(seconds=0.5)), ts.from_datetime(when + timedelta(seconds=0.5))
    out = []
    for prn, (name, l1, l2) in sorted(tles.items()):
        sat = EarthSatellite(l1, l2, name, ts)
        a, b = (sat - topo).at(t0), (sat - topo).at(t1)
        alt, az, _ = a.altaz()
        range_rate = b.distance().m - a.distance().m  # m/s
        out.append(SkySatellite(prn, name, float(alt.degrees), float(az.degrees), -range_rate / _C * L1_HZ))
    return out
