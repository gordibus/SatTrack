"""Bande aviation : noms de canaux 8,33 kHz et choix du role a ecouter selon la phase de vol.

Les cartes donnent des *noms de canaux* a espacement 8,33 kHz : le canal 119.255 est emis
sur 119,250 MHz, le canal 121.610 sur 121,6083 MHz. channel_to_hz fait la conversion.
Les frequences elles-memes sont dans des jeux de donnees (satrx.radio.frequencies).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


def channel_to_hz(channel: str) -> int:
    """Nom de canal aviation ('121.610') -> frequence reelle en Hz (121 608 333)."""
    khz = round(float(channel) * 1000)
    base, rem = khz - khz % 25, khz % 25
    offsets = {0: 0.0, 5: 0.0, 10: 25 / 3, 15: 50 / 3}
    if rem not in offsets:
        raise ValueError(f"{channel} n'est pas un canal aviation valide")
    return round((base + offsets[rem]) * 1000)


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))


@dataclass(frozen=True)
class Suggestion:
    phase: str               # texte court : "Approche", "Au sol"...
    reason: str              # pourquoi ce choix, pour l'utilisateur
    roles: tuple[str, ...]   # roles a essayer, du plus probable au moins probable


def suggest(altitude_ft: Optional[float], vertical_rate_fpm: Optional[float], speed_kt: Optional[float],
            lat: Optional[float], lon: Optional[float], airport_lat: float, airport_lon: float,
            airport: str = "l'aéroport") -> Suggestion:
    """Roles a ecouter pour un avion pres d'un aeroport, d'apres sa phase de vol.

    L'ADS-B ne dit pas sur quelle frequence parle le pilote : c'est une estimation.
    """
    dist = distance_km(lat, lon, airport_lat, airport_lon) if lat is not None and lon is not None else None
    climbing = vertical_rate_fpm is not None and vertical_rate_fpm > 300
    descending = vertical_rate_fpm is not None and vertical_rate_fpm < -300
    where = f"à {dist:.0f} km de {airport}" if dist is not None else "position inconnue"

    if (altitude_ft is not None and altitude_ft < 300) or (speed_kt is not None and speed_kt < 60):
        return Suggestion("Au sol", f"vitesse faible, {where}", ("sol", "tour", "prevol"))
    if altitude_ft is None:
        return Suggestion("Inconnue", "altitude pas encore reçue", ("tour", "app_arr", "app_dep"))
    if dist is not None and dist > 90:
        return Suggestion("En route", f"{where} : il parle au contrôle en route", ("en_route",))
    if altitude_ft < 4000 and (dist is None or dist < 15):
        roles = ("tour", "app_dep") if climbing else ("tour", "app_arr")
        return Suggestion("Décollage" if climbing else "Atterrissage" if descending else "Abords de la piste",
                          f"{altitude_ft:.0f} ft, {where}", roles)
    if altitude_ft < 20000:
        if climbing:
            return Suggestion("Montée", f"{altitude_ft:.0f} ft en montée, {where}", ("app_dep", "tour"))
        if descending:
            return Suggestion("Descente", f"{altitude_ft:.0f} ft en descente, {where}", ("app_arr", "tour"))
        return Suggestion("Approche", f"{altitude_ft:.0f} ft, {where}", ("app_arr", "app_dep"))
    return Suggestion("Croisière", f"{altitude_ft:.0f} ft : il parle au contrôle en route", ("en_route",))
