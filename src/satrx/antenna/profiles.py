"""Antennes disponibles et antenne branchee : ce qu'elles peuvent reellement recevoir.

Une antenne ne recoit bien que dans sa bande. Hors bande, le gain s'effondre : viser
un satellite a 137 MHz avec une Yagi 806-896 MHz ne donne rien, meme en le suivant
parfaitement. Ce module sert a le dire avant de lancer une capture.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional


@dataclass(frozen=True)
class Antenna:
    id: str
    name: str
    lo_hz: int
    hi_hz: int
    directional: bool        # vrai : il faut la pointer (monture) ; faux : recoit tout le ciel
    gain_dbi: float = 0.0
    note: str = ""
    builtin: bool = False

    def covers(self, freq_hz: float) -> bool:
        return self.lo_hz <= freq_hz <= self.hi_hz

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Antennes de depart ; on peut en ajouter ou les retirer de la liste.
BUILTIN: tuple[Antenna, ...] = (
    Antenna("yagi_868", "Yagi Delock 806-896 MHz", 806_000_000, 896_000_000, True, 10.0,
            "LoRa 868 MHz, 4G bande 800. À pointer avec la monture.", True),
    Antenna("omni_4g", "Omnidirectionnelle 4G (disques)", 700_000_000, 2_700_000_000, False, 3.0,
            "Avions 1090 MHz, Iridium, LoRa 868. Reçoit aussi un peu la FM.", True),
    Antenna("telescopique", "Télescopique du HackRF", 75_000_000, 1_000_000_000, False, 2.0,
            "À déplier selon la fréquence : 53 cm pour 137 MHz, 17 cm pour 435 MHz.", True),
    Antenna("v_dipole_137", "V-dipôle 137 MHz (2 brins de 53 cm)", 130_000_000, 146_000_000, False, 2.0,
            "Meteor et NOAA. À plat, V à 120°, dehors.", True),
)


@dataclass(frozen=True)
class Suitability:
    ok: bool
    reason: str  # court, affichable tel quel ; vide si tout va bien


def suitability(antenna: Optional[Antenna], freq_hz: Optional[float]) -> Suitability:
    """L'antenne branchee peut-elle recevoir cette frequence ?"""
    if antenna is None:
        return Suitability(False, "aucune antenne déclarée")
    if freq_hz is None:
        return Suitability(True, "")
    if antenna.covers(freq_hz):
        return Suitability(True, "")
    lo, hi = antenna.lo_hz / 1e6, antenna.hi_hz / 1e6
    return Suitability(False, f"hors bande de l'antenne ({lo:g}–{hi:g} MHz)")


class AntennaStore:
    """data/antennas.json : antennes ajoutees, antennes fournies masquees, antenne branchee."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        return {"connected": data.get("connected"), "custom": data.get("custom", []), "hidden": data.get("hidden", [])}

    def _save(self, data: dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self._path)

    def list(self) -> list[Antenna]:
        data = self._load()
        out = [a for a in BUILTIN if a.id not in data["hidden"]]
        for raw in data["custom"]:
            try:
                out.append(Antenna(**{**raw, "builtin": False}))
            except TypeError:
                continue  # entree abimee a la main : on l'ignore
        return out

    def connected(self) -> Optional[Antenna]:
        wanted = self._load()["connected"]
        return next((a for a in self.list() if a.id == wanted), None)

    def connect(self, antenna_id: Optional[str]) -> Optional[Antenna]:
        data = self._load()
        if antenna_id is not None and all(a.id != antenna_id for a in self.list()):
            raise KeyError(antenna_id)
        data["connected"] = antenna_id
        self._save(data)
        return self.connected()

    def add(self, name: str, lo_mhz: float, hi_mhz: float, directional: bool, gain_dbi: float = 0.0,
            note: str = "") -> Antenna:
        name = name.strip()
        if not name:
            raise ValueError("le nom est vide")
        if not (1 <= lo_mhz < hi_mhz <= 6000):
            raise ValueError("bande invalide : de 1 à 6000 MHz, début avant la fin")
        if not -10 <= gain_dbi <= 40:
            raise ValueError("gain invalide : de -10 à 40 dBi")
        data = self._load()
        base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "antenne"
        taken = {a.id for a in BUILTIN} | {c.get("id") for c in data["custom"]}
        new_id, k = base, 2
        while new_id in taken:
            new_id, k = f"{base}_{k}", k + 1
        a = Antenna(new_id, name, round(lo_mhz * 1e6), round(hi_mhz * 1e6), directional, gain_dbi, note.strip())
        data["custom"].append({key: v for key, v in a.to_dict().items() if key != "builtin"})
        self._save(data)
        return a

    def remove(self, antenna_id: str) -> None:
        data = self._load()
        if any(a.id == antenna_id for a in BUILTIN):
            if antenna_id not in data["hidden"]:
                data["hidden"].append(antenna_id)
        elif any(c.get("id") == antenna_id for c in data["custom"]):
            data["custom"] = [c for c in data["custom"] if c.get("id") != antenna_id]
        else:
            raise KeyError(antenna_id)
        if data["connected"] == antenna_id:
            data["connected"] = None
        self._save(data)
