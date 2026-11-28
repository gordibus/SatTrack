"""Test d'antenne : niveau recu sur des emetteurs permanents connus, bande par bande.

Les radios FM, la TNT, les relais 4G et le WiFi emettent en continu : s'ils ressortent
nettement du bruit, l'antenne branchee recoit bien dans cette zone du spectre. C'est une
mesure relative (pas de calibration), suffisante pour voir ou l'antenne est sourde.
"""
from __future__ import annotations

import csv
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class RefBand:
    key: str
    label: str
    lo_mhz: float
    hi_mhz: float


# Emissions permanentes en France (liaisons descendantes pour le mobile).
REFERENCE_BANDS: tuple[RefBand, ...] = (
    RefBand("fm", "Radio FM", 87.5, 108.0),
    RefBand("dab", "Radio numérique DAB+", 174.0, 230.0),
    RefBand("tnt", "Télévision TNT", 470.0, 694.0),
    RefBand("4g700", "4G / 5G 700", 758.0, 788.0),
    RefBand("4g800", "4G 800", 791.0, 821.0),
    RefBand("gsm900", "2G / 3G / 4G 900", 925.0, 960.0),
    RefBand("4g1800", "4G 1800", 1805.0, 1880.0),
    RefBand("3g2100", "3G / 4G 2100", 2110.0, 2170.0),
    RefBand("wifi", "WiFi 2,4 GHz", 2400.0, 2483.5),
    RefBand("4g2600", "4G 2600", 2620.0, 2690.0),
)
SWEEP_LO_MHZ, SWEEP_HI_MHZ = 80, 2700
GOOD_DB, WEAK_DB = 15.0, 6.0


def sweep(seconds: float, lna_db: int = 24, vga_db: int = 20) -> tuple[np.ndarray, np.ndarray]:
    """Balaye 80-2700 MHz ; renvoie (frequences en MHz, puissance moyenne en dB) par case de 1 MHz."""
    fd, path = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    try:
        proc = subprocess.Popen(
            ["hackrf_sweep", "-f", f"{SWEEP_LO_MHZ}:{SWEEP_HI_MHZ}", "-w", "1000000",
             "-l", str(lna_db), "-g", str(vga_db), "-r", path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        time.sleep(seconds)
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        acc: dict[float, list[float]] = {}
        with open(path, newline="") as fh:
            for row in csv.reader(fh):
                try:
                    lo, width = int(row[2]), float(row[4])
                    values = [float(v) for v in row[6:]]
                except (IndexError, ValueError):
                    continue  # derniere ligne coupee par l'arret
                for k, v in enumerate(values):
                    acc.setdefault(round((lo + (k + 0.5) * width) / 1e6, 3), []).append(10 ** (v / 10))
    finally:
        Path(path).unlink(missing_ok=True)
    freqs = np.array(sorted(acc))
    return freqs, np.array([10 * np.log10(np.mean(acc[f])) for f in freqs])


def analyse(freqs_mhz: np.ndarray, power_db: np.ndarray) -> list[dict[str, object]]:
    """Niveau de chaque bande de reference au-dessus du bruit propre du recepteur."""
    if len(freqs_mhz) == 0:
        return []
    out = []
    for b in REFERENCE_BANDS:
        inside = (freqs_mhz >= b.lo_mhz) & (freqs_mhz <= b.hi_mhz)
        # Bruit local : cases calmes autour de la bande (le plancher du HackRF varie avec la frequence).
        around = (freqs_mhz >= b.lo_mhz - 150) & (freqs_mhz <= b.hi_mhz + 150)
        if not inside.any():
            continue
        floor = float(np.percentile(power_db[around], 10))
        level = float(np.percentile(power_db[inside], 90)) - floor
        verdict = "bon" if level >= GOOD_DB else "faible" if level >= WEAK_DB else "rien"
        out.append({"key": b.key, "label": b.label, "lo_mhz": b.lo_mhz, "hi_mhz": b.hi_mhz,
                    "level_db": round(level, 1), "verdict": verdict})
    return out
