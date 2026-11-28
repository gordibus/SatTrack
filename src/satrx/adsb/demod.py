"""Demodulation Mode S a 2 MS/s (2 echantillons par bit de 1 us).

Meme principe que le dump1090 historique : detection du preambule (impulsions a
0 ; 1 ; 3,5 ; 4,5 us), puis chaque bit PPM se lit en comparant ses deux demi-bits.
Seuls les messages longs (112 bits) au CRC correct sont gardes par l'appelant.
"""
from __future__ import annotations

import numpy as np

from satrx.adsb.crc import is_valid

SAMPLE_RATE_HZ = 2_000_000
PREAMBLE_SAMPLES = 16
LONG_BITS = 112
LONG_SAMPLES = PREAMBLE_SAMPLES + 2 * LONG_BITS  # 240


def magnitude(iq_int8: np.ndarray) -> np.ndarray:
    """|IQ| pour un flux int8 entrelace I, Q (format de hackrf_transfer)."""
    iq = iq_int8.astype(np.float32).reshape(-1, 2)
    return np.hypot(iq[:, 0], iq[:, 1])


def _preamble_candidates(m: np.ndarray) -> np.ndarray:
    """Indices ou la forme du preambule Mode S est presente."""
    n = len(m) - LONG_SAMPLES
    if n <= 0:
        return np.empty(0, dtype=np.int64)
    s = [m[k:k + n] for k in range(16)]
    shape = ((s[0] > s[1]) & (s[1] < s[2]) & (s[2] > s[3]) & (s[3] < s[0])
             & (s[4] < s[0]) & (s[5] < s[0]) & (s[6] < s[0])
             & (s[7] > s[8]) & (s[8] < s[9]) & (s[9] > s[6]))
    high = (s[0] + s[2] + s[7] + s[9]) / 6.0
    quiet = (s[4] < high) & (s[5] < high) & (s[11] < high) & (s[12] < high) & (s[13] < high) & (s[14] < high)
    return np.nonzero(shape & quiet)[0]


def _bits_at(m: np.ndarray, start: int) -> np.ndarray:
    data = m[start + PREAMBLE_SAMPLES:start + LONG_SAMPLES]
    return (data[0::2] > data[1::2]).astype(np.uint8)


def find_messages(m: np.ndarray) -> list[tuple[int, bytes]]:
    """(indice d'echantillon, 14 octets) pour chaque preambule suivi d'un message long.

    Le CRC n'est pas verifie ici (voir satrx.adsb.decode.parse).
    """
    out: list[tuple[int, bytes]] = []
    skip_until = -1
    for idx in _preamble_candidates(m):
        if idx < skip_until:
            continue
        bits = _bits_at(m, int(idx))
        df = int(bits[0]) << 4 | int(bits[1]) << 3 | int(bits[2]) << 2 | int(bits[3]) << 1 | int(bits[4])
        if df not in (17, 18):
            continue
        msg = np.packbits(bits).tobytes()
        out.append((int(idx), msg))
        # Un faux preambule dans le bruit ne doit pas masquer un vrai message juste
        # derriere : on ne saute la trame que si son CRC est correct.
        if is_valid(msg):
            skip_until = int(idx) + LONG_SAMPLES
    return out


class StreamDemodulator:
    """Demodule un flux continu par blocs en gardant la fin du bloc precedent."""

    def __init__(self) -> None:
        self._tail = np.empty(0, dtype=np.float32)

    def feed(self, iq_int8: np.ndarray) -> list[bytes]:
        m = np.concatenate([self._tail, magnitude(iq_int8)])
        # find_messages ne regarde que les debuts suivis d'un message complet : les
        # LONG_SAMPLES derniers echantillons sont rejoues au bloc suivant.
        self._tail = m[max(len(m) - LONG_SAMPLES, 0):]
        return [msg for _idx, msg in find_messages(m)]
