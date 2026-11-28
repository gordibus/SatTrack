"""Type d'orbite d'un satellite (defilant / geostationnaire) et pointage fixe."""
from __future__ import annotations

import math
from typing import Literal

from skyfield.api import EarthSatellite
from skyfield.timelib import Time

from satrx.tracking.passes import station_topos
from satrx.tracking.station import GroundStation

OrbitClass = Literal["geostationnaire", "defilant"]

# Un geostationnaire fait un tour par jour sideral (1.0027 tour/jour solaire).
_GEO_REV_PER_DAY = (0.95, 1.05)


def revolutions_per_day(satellite: EarthSatellite) -> float:
    """Mouvement moyen du TLE en tours par jour."""
    return satellite.model.no_kozai * 1440.0 / (2.0 * math.pi)


def orbit_class(satellite: EarthSatellite) -> OrbitClass:
    lo, hi = _GEO_REV_PER_DAY
    return "geostationnaire" if lo <= revolutions_per_day(satellite) <= hi else "defilant"


def pointing_at(satellite: EarthSatellite, station: GroundStation, t: Time) -> tuple[float, float]:
    """(azimut, hauteur) en degres du satellite vu de la station a l'instant t."""
    elevation, azimuth, _distance = (satellite - station_topos(station)).at(t).altaz()
    return azimuth.degrees, elevation.degrees
