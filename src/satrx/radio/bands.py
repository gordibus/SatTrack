"""Bandes proposees au scanner et reperage des frequences actives dans un balayage hackrf_sweep."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Band:
    key: str
    label: str
    lo_hz: int
    hi_hz: int
    mode: str          # demodulation pour ecouter : am, nfm, wfm
    grid_hz: int       # pas des canaux
    width_hz: int      # largeur d'une emission : deux pics plus proches sont la meme
    bin_hz: int        # resolution du balayage
    lna_db: int = 32
    vga_db: int = 30
    note: str = ""


BANDS: tuple[Band, ...] = (
    # Gains mesures sur place : 32/24 trouve 30 stations sans saturer ;
    # 16/16 n'en trouvait que 6.
    Band("fm", "Radio FM", 87_500_000, 108_000_000, "wfm", 100_000, 200_000, 20_000, 32, 24,
         "stations de radio, en mono"),
    Band("aviation", "Aviation (voix)", 118_000_000, 137_000_000, "am", 25_000, 25_000, 4_000,
         note="tour, approche, ATIS ; échanges brefs, scanne plusieurs secondes"),
    Band("amateur_2m", "Radioamateurs 2 m", 144_000_000, 146_000_000, "nfm", 12_500, 12_500, 4_000,
         note="relais et contacts locaux, souvent en soirée"),
    Band("marine", "VHF marine", 156_000_000, 163_000_000, "nfm", 25_000, 25_000, 4_000,
         note="peu probable loin de la côte ou d'un fleuve"),
    Band("amateur_70cm", "Radioamateurs 70 cm", 430_000_000, 440_000_000, "nfm", 12_500, 12_500, 4_000),
    Band("pmr446", "PMR446 (talkies-walkies)", 446_000_000, 446_200_000, "nfm", 12_500, 12_500, 4_000,
         note="talkies-walkies grand public : portée de quelques centaines de mètres"),
)


def band(key: str) -> Band:
    for b in BANDS:
        if b.key == key:
            return b
    raise KeyError(key)


def custom_band(lo_hz: int, hi_hz: int, mode: str) -> Band:
    if mode not in ("am", "nfm", "wfm"):
        raise ValueError(f"mode inconnu : {mode}")
    if not 1_000_000 <= lo_hz < hi_hz <= 6_000_000_000:
        raise ValueError("plage invalide (1 MHz – 6 GHz, début < fin)")
    if hi_hz - lo_hz > 200_000_000:
        raise ValueError("plage trop large : 200 MHz au plus")
    grid = {"am": 25_000, "nfm": 12_500, "wfm": 100_000}[mode]
    width = {"am": 25_000, "nfm": 12_500, "wfm": 200_000}[mode]
    return Band("custom", "Plage personnalisée", lo_hz, hi_hz, mode, grid, width, 20_000 if mode == "wfm" else 4_000)


def find_active(freqs: np.ndarray, peak_db: np.ndarray, b: Band, threshold_db: float = 10.0,
                limit: int = 30, skip_hz: tuple[int, ...] = ()) -> tuple[float, list[dict[str, float]]]:
    """Frequences actives : pic du balayage au moins `threshold_db` au-dessus du bruit de la bande.

    Les pics sont recales sur la grille des canaux, puis on ne garde que le plus fort parmi
    ceux plus proches que la largeur d'une emission (une station FM occupe 200 kHz).
    skip_hz : raies connues du recepteur, a ignorer.
    """
    sel = (freqs >= b.lo_hz) & (freqs <= b.hi_hz)
    if not sel.any():
        return 0.0, []
    f, p = freqs[sel], peak_db[sel]
    floor = float(np.median(p))
    first = -(-b.lo_hz // b.grid_hz) * b.grid_hz
    if b.key == "pmr446":
        first = 446_006_250  # canaux PMR446 : 446,00625 + n x 12,5 kHz
    candidates = []
    for c in range(first, b.hi_hz + 1, b.grid_hz):
        if any(abs(c - s) < b.grid_hz / 2 for s in skip_hz):
            continue
        near = np.abs(f - c) <= max(b.grid_hz / 2, b.bin_hz)
        if near.any():
            level = float(p[near].max()) - floor
            if level >= threshold_db:
                candidates.append((level, c))
    # Sommets : pour chaque palier de niveau (a 0,5 dB pres), son milieu s'il domine ses voisins
    # a moins d'une largeur d'emission. Une station FM large et plate n'est ainsi comptee qu'une fois.
    candidates.sort(key=lambda x: x[1])
    tops: list[tuple[float, int]] = []
    i = 0
    while i < len(candidates):
        j = i
        while (j + 1 < len(candidates) and candidates[j + 1][1] - candidates[j][1] <= b.grid_hz
               and abs(candidates[j + 1][0] - candidates[i][0]) <= 0.5):
            j += 1
        level, mid = max(x[0] for x in candidates[i:j + 1]), candidates[(i + j) // 2][1]
        lo, hi = candidates[i][1], candidates[j][1]
        if all(lv <= level for lv, c in candidates if abs(c - mid) < b.width_hz and not lo <= c <= hi):
            tops.append((level, mid))
        i = j + 1
    kept: list[tuple[float, int]] = []
    for level, c in sorted(tops, reverse=True):
        if all(abs(c - k) >= b.width_hz for _, k in kept):
            kept.append((level, c))
    kept = kept[:limit]
    kept.sort(key=lambda x: x[1])
    return floor, [{"freq_hz": c, "above_floor_db": round(level, 1)} for level, c in kept]
