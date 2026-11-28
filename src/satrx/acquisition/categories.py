"""Categories de mission des satellites et decodeur associe.

La categorie (meteo, radioamateur, ...) est reglable par satellite ; les reglages
de l'utilisateur sont stockes dans un fichier JSON (data/categories.json) et
priment sur les valeurs par defaut ci-dessous. La categorie, combinee a la
modulation, determine le decodeur a utiliser apres une capture.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    # modulation -> decodeur disponible dans satrx (None = enregistrement brut seulement)
    decoders: dict[str, str]


CATEGORIES: dict[str, Category] = {
    "meteo": Category("meteo", "Météo", {"LRPT": "lrpt"}),
    "amateur": Category("amateur", "Radioamateur", {}),
    "station": Category("station", "Station spatiale", {}),
    "autre": Category("autre", "Autre", {}),
}
DEFAULT_CATEGORY = "autre"

DEFAULT_BY_NORAD: dict[int, str] = {
    57166: "meteo",   # METEOR-M2 3
    59051: "meteo",   # METEOR-M2 4
    40069: "meteo",   # METEOR-M2 2
    28654: "meteo",   # NOAA 18
    33591: "meteo",   # NOAA 19
    25338: "meteo",   # NOAA 15
    38552: "meteo",   # METEOSAT-10
    40732: "meteo",   # METEOSAT-11
    25544: "station",  # ISS
    43700: "amateur",  # ES'HAIL 2 (QO-100)
}


@dataclass(frozen=True)
class GeoSatellite:
    """Satellite geostationnaire suivi en pointage fixe."""

    norad_id: int
    name: str
    downlink: str  # description de la liaison descendante (bande, usage)


GEO_SATELLITES: list[GeoSatellite] = [
    GeoSatellite(43700, "QO-100 (ES'HAIL 2)", "10489,5–10490 MHz (transpondeur bande étroite) — parabole + LNB"),
    GeoSatellite(40732, "METEOSAT-11", "1695 MHz HRIT/LRIT (≈ arrêté au profit de MTG) — parabole + LNA"),
    GeoSatellite(38552, "METEOSAT-10", "1695 MHz HRIT/LRIT — parabole + LNA"),
]


def load_overrides(path: Path) -> dict[int, str]:
    """Categories choisies par l'utilisateur ({norad_id: cle}) ; {} si absent ou invalide."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {int(k): v for k, v in raw.items() if v in CATEGORIES}


def save_overrides(path: Path, overrides: dict[int, str]) -> None:
    bad = [v for v in overrides.values() if v not in CATEGORIES]
    if bad:
        raise ValueError(f"categorie inconnue : {bad[0]!r}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({str(k): v for k, v in sorted(overrides.items())}, indent=2), encoding="utf-8")


def category_of(norad_id: int, overrides: Optional[dict[int, str]] = None) -> str:
    if overrides and norad_id in overrides:
        return overrides[norad_id]
    return DEFAULT_BY_NORAD.get(norad_id, DEFAULT_CATEGORY)


def decoder_for(category: str, modulation: Optional[str]) -> Optional[str]:
    """Decodeur satrx pour une categorie et une modulation, ou None."""
    cat = CATEGORIES.get(category)
    if cat is None or modulation is None:
        return None
    return cat.decoders.get(modulation.upper())
