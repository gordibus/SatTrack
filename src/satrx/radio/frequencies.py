"""Jeux de frequences radio, un fichier JSON par jeu dans data/frequencies/.

Le jeu "Paris-Charles de Gaulle" est fourni avec SatRX (lecture seule, recree s'il manque) ;
l'utilisateur cree les siens, les complete, les importe ou les exporte. Format d'un fichier :

    {"id": "lfpg", "name": "...", "source": "...", "builtin": false,
     "airport": {"lat": 49.0097, "lon": 2.5479},          # facultatif : sert au choix par phase de vol
     "entries": [{"id": "...", "channel": "119.255", "role": "tour", "label": "Tour pistes 09/27",
                  "mode": "am"}]}                          # am, nfm (FM etroite) ou wfm (radio FM) ; am par defaut

`channel` est la frequence telle qu'ecrite sur les cartes, en MHz ; dans la bande aviation un
nom de canal 8,33 kHz est converti en vraie frequence (voir airband.channel_to_hz).
"""
from __future__ import annotations

import json
import re
import threading
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from satrx.radio.airband import channel_to_hz

ROLES = {
    "atis": "ATIS (météo, en continu)",
    "prevol": "Prévol / clairances",
    "sol": "Sol (roulage)",
    "tour": "Tour (décollages, atterrissages)",
    "app_arr": "Approche arrivées",
    "app_dep": "Approche départs",
    "transit": "Transit",
    "en_route": "Contrôle en route",
    "secours": "Secours",
    "autre": "Autre",
}

MODES = {"am": "AM", "nfm": "FM étroite", "wfm": "FM large (radio)"}

AIRBAND_LO_HZ = 118_000_000
AIRBAND_HI_HZ = 137_000_000


def parse_frequency(text: str) -> int:
    """'119,255' ou '119.255' (MHz) -> Hz. Dans la bande aviation, un nom de canal 8,33 kHz valide est converti."""
    value = str(text).strip().replace(",", ".")
    try:
        mhz = float(value)
    except ValueError:
        raise ValueError(f"« {text} » n'est pas une fréquence en MHz") from None
    if not 1.0 <= mhz <= 6000.0:
        raise ValueError("fréquence hors de la plage du HackRF (1 MHz – 6 GHz)")
    if AIRBAND_LO_HZ <= mhz * 1e6 < AIRBAND_HI_HZ:
        try:
            return channel_to_hz(f"{mhz:.3f}")
        except ValueError:
            pass  # pas un nom de canal : frequence exacte
    return round(mhz * 1_000_000)


@dataclass
class Entry:
    id: str
    channel: str
    role: str
    label: str
    mode: str = "am"

    @property
    def freq_hz(self) -> int:
        return parse_frequency(self.channel)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "channel": self.channel, "role": self.role, "label": self.label,
                "mode": self.mode, "freq_hz": self.freq_hz}


@dataclass
class FreqSet:
    id: str
    name: str
    source: str = ""
    builtin: bool = False
    airport_lat: Optional[float] = None
    airport_lon: Optional[float] = None
    entries: list[Entry] = field(default_factory=list)

    def to_dict(self, with_freq: bool = True) -> dict[str, Any]:
        d: dict[str, Any] = {"id": self.id, "name": self.name, "source": self.source, "builtin": self.builtin,
                             "entries": [e.to_dict() if with_freq else
                                         {"id": e.id, "channel": e.channel, "role": e.role, "label": e.label,
                                          "mode": e.mode}
                                         for e in self.entries]}
        if self.airport_lat is not None and self.airport_lon is not None:
            d["airport"] = {"lat": self.airport_lat, "lon": self.airport_lon}
        return d


def _entry_from(raw: Any) -> Entry:
    if not isinstance(raw, dict):
        raise ValueError("chaque fréquence doit être un objet")
    channel = str(raw.get("channel", raw.get("freq_mhz", ""))).strip()
    parse_frequency(channel)
    role = str(raw.get("role", "autre"))
    if role not in ROLES:
        role = "autre"
    label = str(raw.get("label", "")).strip() or channel
    mode = str(raw.get("mode", "am"))
    if mode not in MODES:
        raise ValueError(f"mode « {mode} » inconnu (am, nfm ou wfm)")
    return Entry(str(raw.get("id") or uuid.uuid4().hex[:8]), channel, role, label[:80], mode)


def set_from_dict(raw: Any) -> FreqSet:
    """Valide un jeu (fichier ou import) ; leve ValueError avec un message lisible."""
    if not isinstance(raw, dict):
        raise ValueError("le fichier doit contenir un objet JSON")
    name = str(raw.get("name", "")).strip()
    if not name:
        raise ValueError("le jeu n'a pas de nom (« name »)")
    entries_raw = raw.get("entries", [])
    if not isinstance(entries_raw, list):
        raise ValueError("« entries » doit être une liste")
    entries = []
    for i, e in enumerate(entries_raw):
        try:
            entries.append(_entry_from(e))
        except ValueError as exc:
            raise ValueError(f"fréquence n° {i + 1} : {exc}") from None
    airport = raw.get("airport") if isinstance(raw.get("airport"), dict) else {}
    lat, lon = airport.get("lat"), airport.get("lon")
    if lat is not None and lon is not None:
        lat, lon = float(lat), float(lon)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("position de l'aéroport invalide")
    else:
        lat = lon = None
    return FreqSet(str(raw.get("id", "")), name[:80], str(raw.get("source", ""))[:200],
                   bool(raw.get("builtin", False)), lat, lon, entries)


def _slug(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:40] or "jeu"


# --- Jeu fourni : Paris-Charles de Gaulle ------------------------------------------------
# Source : SIA, AIP France AD 2 LFPG (amendement 06/26, en vigueur le 11 juin 2026). Les
# frequences changent parfois (nuit, travaux, nouvel AIRAC) : verifier l'AIP en cas de doute.
_LFPG_ENTRIES = [
    ("128.230", "atis", "ATIS De Gaulle (FR)"), ("127.130", "atis", "ATIS De Gaulle (EN)"),
    ("121.840", "prevol", "Prévol"), ("121.730", "prevol", "Prévol"),
    ("121.610", "sol", "Sol nord"), ("121.780", "sol", "Sol nord"),
    ("121.810", "sol", "Sol sud"), ("121.980", "sol", "Sol sud"),
    ("119.255", "tour", "Tour pistes 09/27"), ("123.605", "tour", "Tour pistes 09/27"),
    ("120.905", "tour", "Tour pistes 08/26"), ("118.655", "tour", "Tour pistes 08/26"),
    ("121.155", "app_arr", "Approche arrivées (VEBEK)"), ("125.830", "app_arr", "Approche arrivées (OKIPA, BANOX)"),
    ("118.155", "app_arr", "Approche arrivées (OKIPA, BANOX)"),
    ("124.355", "app_dep", "Approche départs"), ("131.205", "app_dep", "Approche départs"),
    ("133.380", "app_dep", "Approche départs"),
    ("119.855", "transit", "Transit Le Bourget / Pontoise"),
    ("120.655", "secours", "Secours"), ("119.630", "secours", "Secours"), ("125.330", "secours", "Secours"),
    ("126.580", "secours", "Secours approche"),
]

BUILTIN_SETS = [
    FreqSet("lfpg", "Paris-Charles de Gaulle", "SIA, AIP LFPG (amendement 06/26, juin 2026) — préparé par SatRX",
            True, 49.0097, 2.5479,
            [Entry(f"lfpg-{i}", ch, role, label) for i, (ch, role, label) in enumerate(_LFPG_ENTRIES)]),
]


class FrequencyStore:
    def __init__(self, directory: Path) -> None:
        self._dir = Path(directory)
        self._lock = threading.Lock()

    def _path(self, set_id: str) -> Path:
        return self._dir / f"{set_id}.json"

    def _write(self, s: FreqSet) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path(s.id).with_suffix(".json.tmp")
        tmp.write_text(json.dumps(s.to_dict(with_freq=False), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._path(s.id))

    def _load_all(self) -> dict[str, FreqSet]:
        for b in BUILTIN_SETS:  # le jeu fourni est recree s'il a ete supprime
            if not self._path(b.id).exists():
                self._write(b)
        sets: dict[str, FreqSet] = {}
        for path in sorted(self._dir.glob("*.json")):
            try:
                s = set_from_dict(json.loads(path.read_text(encoding="utf-8")))
            except (ValueError, json.JSONDecodeError):
                continue  # fichier abime : ignore plutot que de tout bloquer
            s.id = path.stem
            s.builtin = any(b.id == s.id for b in BUILTIN_SETS)
            sets[s.id] = s
        return sets

    def list(self) -> list[FreqSet]:
        with self._lock:
            sets = self._load_all()
        return sorted(sets.values(), key=lambda s: (not s.builtin, s.name.lower()))

    def get(self, set_id: str) -> FreqSet:
        with self._lock:
            s = self._load_all().get(set_id)
        if s is None:
            raise KeyError(set_id)
        return s

    def _new_id(self, name: str, taken: set[str]) -> str:
        base = _slug(name)
        sid, n = base, 2
        while sid in taken:
            sid, n = f"{base}-{n}", n + 1
        return sid

    def _editable(self, sets: dict[str, FreqSet], set_id: str) -> FreqSet:
        s = sets.get(set_id)
        if s is None:
            raise KeyError(set_id)
        if s.builtin:
            raise PermissionError("le jeu fourni ne se modifie pas : duplique-le pour le changer")
        return s

    def create(self, name: str, source: str = "", airport_lat: Optional[float] = None,
               airport_lon: Optional[float] = None) -> FreqSet:
        s = set_from_dict({"name": name, "source": source,
                           "airport": {"lat": airport_lat, "lon": airport_lon}})
        with self._lock:
            sets = self._load_all()
            s.id = self._new_id(s.name, set(sets))
            self._write(s)
        return s

    def import_set(self, raw: Any) -> FreqSet:
        s = set_from_dict(raw)
        s.builtin = False
        with self._lock:
            sets = self._load_all()
            s.id = self._new_id(s.name, set(sets))
            self._write(s)
        return s

    def duplicate(self, set_id: str) -> FreqSet:
        original = self.get(set_id)
        copy = original.to_dict(with_freq=False)
        copy["name"] = f"{original.name} (copie)"
        copy["builtin"] = False
        for e in copy["entries"]:
            e["id"] = uuid.uuid4().hex[:8]
        return self.import_set(copy)

    def delete(self, set_id: str) -> None:
        with self._lock:
            self._editable(self._load_all(), set_id)
            self._path(set_id).unlink()

    def add_entry(self, set_id: str, channel: str, role: str, label: str, mode: str = "am") -> Entry:
        entry = _entry_from({"channel": channel, "role": role, "label": label, "mode": mode})
        with self._lock:
            s = self._editable(self._load_all(), set_id)
            if any(e.freq_hz == entry.freq_hz for e in s.entries):
                raise ValueError(f"{channel} est déjà dans ce jeu")
            s.entries.append(entry)
            self._write(s)
        return entry

    def delete_entry(self, set_id: str, entry_id: str) -> None:
        with self._lock:
            s = self._editable(self._load_all(), set_id)
            kept = [e for e in s.entries if e.id != entry_id]
            if len(kept) == len(s.entries):
                raise KeyError(entry_id)
            s.entries = kept
            self._write(s)
