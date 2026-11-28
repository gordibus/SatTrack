"""Acquisition GPS L1 C/A : quels satellites GPS sont recus, avec quel Doppler.

Chaque satellite GPS emet sur 1575,42 MHz un code pseudo-aleatoire qui lui est propre
(1023 bribes par milliseconde). Le signal arrive 20 dB sous le bruit : on ne le voit qu'en
le correlant avec le bon code, au bon decalage temporel et a la bonne frequence. Un pic de
correlation net identifie le satellite (son numero PRN) sans aucune ambiguite.

On additionne la puissance de correlation de nombreuses millisecondes. Le glissement du
code pendant ce temps (Doppler et erreur d'horloge du recepteur) se deduit de l'ecart de
frequence teste : le rapport est le meme pour la porteuse et pour le code.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

L1_HZ = 1_575_420_000.0
CHIP_RATE_HZ = 1_023_000.0
CODE_LENGTH = 1023

# Prises du registre G2 definissant le code de chaque satellite (IS-GPS-200, PRN 1 a 32).
_G2_TAPS = {
    1: (2, 6), 2: (3, 7), 3: (4, 8), 4: (5, 9), 5: (1, 9), 6: (2, 10), 7: (1, 8), 8: (2, 9),
    9: (3, 10), 10: (2, 3), 11: (3, 4), 12: (5, 6), 13: (6, 7), 14: (7, 8), 15: (8, 9), 16: (9, 10),
    17: (1, 4), 18: (2, 5), 19: (3, 6), 20: (4, 7), 21: (5, 8), 22: (6, 9), 23: (1, 3), 24: (4, 6),
    25: (5, 7), 26: (6, 8), 27: (7, 9), 28: (8, 10), 29: (1, 6), 30: (2, 7), 31: (3, 8), 32: (4, 9),
}
PRNS = tuple(_G2_TAPS)


def ca_code(prn: int) -> np.ndarray:
    """Code C/A du satellite `prn` : 1023 bribes valant +1 ou -1."""
    a, b = _G2_TAPS[prn]
    g1 = [1] * 10
    g2 = [1] * 10
    out = np.empty(CODE_LENGTH, dtype=np.int8)
    for i in range(CODE_LENGTH):
        out[i] = g1[9] ^ g2[a - 1] ^ g2[b - 1]
        g1 = [g1[2] ^ g1[9]] + g1[:9]
        g2 = [g2[1] ^ g2[2] ^ g2[5] ^ g2[7] ^ g2[8] ^ g2[9]] + g2[:9]
    return (1 - 2 * out).astype(np.int8)  # bit 0 -> +1, bit 1 -> -1


def sampled_code(prn: int, fs_hz: float, n: int) -> np.ndarray:
    """Une milliseconde de code echantillonnee a fs_hz (n echantillons)."""
    idx = (np.arange(n) * CHIP_RATE_HZ / fs_hz).astype(int) % CODE_LENGTH
    return ca_code(prn)[idx].astype(np.float32)


@dataclass(frozen=True)
class Satellite:
    prn: int
    doppler_hz: float      # ecart de frequence observe (Doppler + erreur du recepteur)
    code_phase_ms: float   # debut du code dans la milliseconde
    snr: float             # hauteur du pic en ecarts-types du bruit de correlation
    cn0_db_hz: float       # rapport porteuse / densite de bruit estime


def acquire(iq: np.ndarray, fs_hz: float, prns: tuple[int, ...] = PRNS, doppler_center_hz: float = 0.0,
            doppler_span_hz: float = 10_000.0, threshold: float = 7.0) -> list[Satellite]:
    """Cherche chaque PRN dans `iq` (complexe, centre sur L1). Renvoie les satellites trouves.

    Integration coherente de 1 ms, somme de puissance sur toute la duree fournie.
    `threshold` : pic exige, en ecarts-types au-dessus du bruit de correlation.
    """
    n = int(round(fs_hz / 1000))                     # echantillons par milliseconde
    blocks = len(iq) // n
    if blocks < 20:
        raise ValueError("au moins 20 ms de signal sont necessaires")
    x = (iq[: blocks * n] - iq[: blocks * n].mean()).astype(np.complex64).reshape(blocks, n)
    t = (np.arange(blocks * n) / fs_hz).reshape(blocks, n)
    codes_fft = {p: np.conj(np.fft.fft(sampled_code(p, fs_hz, n))) for p in prns}
    step = 500.0                                      # pas de recherche adapte a 1 ms coherente
    dopplers = doppler_center_hz + np.arange(-doppler_span_hz, doppler_span_hz + step / 2, step)
    k = np.arange(blocks)
    best: dict[int, tuple[float, float, int, np.ndarray]] = {}
    for fd in dopplers:
        spectrum = np.fft.fft(x * np.exp(-2j * np.pi * fd * t), axis=1)
        # Glissement du code par milliseconde, en echantillons : meme rapport que la porteuse.
        shift = np.round(k * (fd / L1_HZ) * n).astype(int)
        for p in prns:
            power = np.abs(np.fft.ifft(spectrum * codes_fft[p], axis=1)) ** 2
            if shift.any():
                # Un Doppler positif comprime le code : son debut arrive de plus en plus tot.
                idx = (np.arange(n)[None, :] - shift[:, None]) % n
                power = np.take_along_axis(power, idx, axis=1)
            total = power.sum(axis=0)
            peak = int(total.argmax())
            # Bruit : tout sauf le voisinage du pic (2 bribes de part et d'autre).
            guard = int(np.ceil(2 * fs_hz / CHIP_RATE_HZ))
            mask = np.ones(n, bool)
            mask[np.arange(peak - guard, peak + guard + 1) % n] = False
            snr = float((total[peak] - total[mask].mean()) / total[mask].std())
            if p not in best or snr > best[p][0]:
                best[p] = (snr, float(fd), peak, total)
    found = []
    for p, (snr, fd, peak, total) in best.items():
        if snr < threshold:
            continue
        mask = np.ones(n, bool)
        guard = int(np.ceil(2 * fs_hz / CHIP_RATE_HZ))
        mask[np.arange(peak - guard, peak + guard + 1) % n] = False
        noise = total[mask].mean()
        # Par milliseconde : puissance du pic = S n^2 + bruit, bruit = N0 fs n -> C/N0 = S fs / (N0 fs).
        cn0 = max((total[peak] - noise) / noise, 1e-9) * 1000.0
        found.append(Satellite(p, fd, peak / n, round(snr, 1), round(10 * np.log10(cn0), 1)))
    return sorted(found, key=lambda s: -s.snr)


def acquire_deep(iq: np.ndarray, fs_hz: float, prn: int, doppler_center_hz: float, doppler_span_hz: float = 4_000.0,
                 coherent_ms: int = 10, chunk_ms: int = 1000) -> tuple[Satellite, np.ndarray]:
    """Recherche sensible d'un satellite dont on connait a peu pres la frequence (signal faible, interieur).

    Correlation cohérente sur `coherent_ms` millisecondes (gain de 10 dB a 10 ms par rapport a
    1 ms), puis somme de puissance sur toute la duree. La frequence est explorée en deux
    temps : pas de 500 Hz avant correlation, puis pas fin par transformee de Fourier le long
    des millisecondes successives. Renvoie le meilleur candidat (a comparer a un seuil) et le
    profil de correlation correspondant.
    """
    n = int(round(fs_hz / 1000))
    blocks = (len(iq) // n) // coherent_ms * coherent_ms
    if blocks < 10 * coherent_ms:
        raise ValueError("signal trop court pour une recherche sensible")
    x = (iq[: blocks * n] - iq[: blocks * n].mean()).astype(np.complex64)
    code_fft = np.conj(np.fft.fft(sampled_code(prn, fs_hz, n))).astype(np.complex64)
    pad = 2 * coherent_ms                                  # pas fin : 1000 / pad Hz
    fine = np.fft.fftfreq(pad, 1e-3)
    best: tuple[float, float, int, np.ndarray] | None = None
    for coarse in doppler_center_hz + np.arange(-doppler_span_hz, doppler_span_hz + 1, 500.0):
        total = np.zeros((pad, n), dtype=np.float64)
        for c0 in range(0, blocks, chunk_ms):
            kb = min(chunk_ms, blocks - c0) // coherent_ms * coherent_ms
            if kb == 0:
                break
            seg = x[c0 * n: (c0 + kb) * n].reshape(kb, n)
            t = (np.arange(c0 * n, (c0 + kb) * n) / fs_hz).reshape(kb, n)
            corr = np.fft.ifft(np.fft.fft(seg * np.exp(-2j * np.pi * coarse * t).astype(np.complex64), axis=1) * code_fft,
                               axis=1)
            shift = np.round((c0 + np.arange(kb)) * (coarse / L1_HZ) * n).astype(int)
            idx = (np.arange(n)[None, :] - shift[:, None]) % n
            corr = np.take_along_axis(corr, idx, axis=1)
            # Somme coherente de `coherent_ms` millisecondes pour chaque ecart fin de frequence.
            groups = np.fft.fft(corr.reshape(kb // coherent_ms, coherent_ms, n), n=pad, axis=1)
            total += (np.abs(groups) ** 2).sum(axis=0)
        fi, peak = np.unravel_index(int(total.argmax()), total.shape)
        row = total[fi]
        guard = int(np.ceil(2 * fs_hz / CHIP_RATE_HZ))
        mask = np.ones(n, bool)
        mask[np.arange(peak - guard, peak + guard + 1) % n] = False
        snr = float((row[peak] - row[mask].mean()) / row[mask].std())
        if best is None or snr > best[0]:
            best = (snr, float(coarse + fine[fi]), int(peak), row.copy())
    assert best is not None
    snr, fd, peak, row = best
    guard = int(np.ceil(2 * fs_hz / CHIP_RATE_HZ))
    mask = np.ones(n, bool)
    mask[np.arange(peak - guard, peak + guard + 1) % n] = False
    noise = row[mask].mean()
    cn0 = max((row[peak] - noise) / noise, 1e-9) * 1000.0 / coherent_ms
    return Satellite(prn, fd, peak / n, round(snr, 1), round(10 * np.log10(cn0), 1)), row
