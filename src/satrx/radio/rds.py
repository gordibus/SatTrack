"""Decodage RDS (nom de la station, RadioText, type de programme), comme sur un autoradio.

Le RDS est une sous-porteuse a 57 kHz dans le signal FM demodule (multiplex), modulee en
BPSK a 1187,5 bit/s avec un codage biphase et differentiel. Chaine, a partir de la sortie
du discriminateur FM a 400 kHz :

1. ramener 57 kHz a 0 Hz, filtrer (+/- 2,4 kHz), decimer par 16 -> 25 kHz ;
2. corriger la rotation de phase residuelle (ecart d'horloge HackRF / station) par la
   methode du carre : le BPSK eleve au carre ne garde que la porteuse ;
3. filtre adapte au symbole biphase, puis horloge bit (recherche initiale de la meilleure
   phase, puis suivi avance/retard) ;
4. decodage differentiel, synchronisation sur les blocs de 26 bits (16 de donnees, 10 de
   controle + mot de decalage A/B/C/C'/D), lecture des groupes 0A/0B (nom) et 2A/2B (texte).
"""
from __future__ import annotations

import time
from typing import Optional

import numpy as np
from scipy import signal

MPX_RATE_HZ = 400_000
_DECIM = 16
RATE_HZ = MPX_RATE_HZ / _DECIM          # 25 kHz
BIT_RATE_HZ = 1187.5
SAMPLES_PER_BIT = RATE_HZ / BIT_RATE_HZ  # 21,05

_POLY = 0x5B9  # x^10 + x^8 + x^7 + x^5 + x^4 + x^3 + 1
OFFSETS = {"A": 0x0FC, "B": 0x198, "C": 0x168, "C'": 0x350, "D": 0x1B4}
_NEXT = {"A": "B", "B": "C", "C": "D", "C'": "D", "D": "A"}

PTY_FR = [
    "Aucun", "Informations", "Actualité", "Infos services", "Sport", "Éducation", "Fiction", "Culture",
    "Sciences", "Variétés", "Pop", "Rock", "Easy listening", "Classique léger", "Classique", "Autre musique",
    "Météo", "Économie", "Jeunesse", "Société", "Religion", "Libre antenne", "Voyage", "Loisirs", "Jazz",
    "Country", "Musique nationale", "Rétro", "Folk", "Documentaire", "Test d'alarme", "Alarme",
]

# Jeu de caracteres RDS (EBU) : ASCII de 0x20 a 0x7D, puis lettres accentuees.
_EXTRA = {0x80: "á", 0x81: "à", 0x82: "é", 0x83: "è", 0x84: "í", 0x85: "ì", 0x86: "ó", 0x87: "ò",
          0x88: "ú", 0x89: "ù", 0x8A: "Ñ", 0x8B: "Ç", 0x8C: "Ş", 0x8D: "ß", 0x8E: "¡", 0x90: "â",
          0x91: "ä", 0x92: "ê", 0x93: "ë", 0x94: "î", 0x95: "ï", 0x96: "ô", 0x97: "ö", 0x98: "û",
          0x99: "ü", 0x9A: "ñ", 0x9B: "ç", 0xC0: "Á", 0xC1: "À", 0xC2: "É", 0xC3: "È", 0xD0: "Â",
          0xD1: "Ä", 0xD2: "Ê", 0xD3: "Ë", 0xD4: "Î", 0xD5: "Ï", 0xD6: "Ô", 0xD7: "Ö", 0xD8: "Û", 0xD9: "Ü"}


def _char(code: int) -> str:
    if 0x20 <= code <= 0x7D:
        return chr(code)
    return _EXTRA.get(code, " ")


def checkword(data: int) -> int:
    """Mot de controle (10 bits) des 16 bits de donnees, avant ajout du mot de decalage."""
    reg = data << 10
    for bit in range(25, 9, -1):
        if reg >> bit & 1:
            reg ^= _POLY << (bit - 10)
    return reg & 0x3FF


def block(data: int, offset: str) -> int:
    """Bloc de 26 bits tel qu'emis : donnees + controle XOR mot de decalage."""
    return (data << 10) | (checkword(data) ^ OFFSETS[offset])


def _offset_of(word: int) -> Optional[str]:
    syndrome = checkword(word >> 10) ^ (word & 0x3FF)
    for name, value in OFFSETS.items():
        if syndrome == value:
            return name
    return None


class RdsDecoder:
    """Recoit la sortie du discriminateur FM (400 kHz) et tient a jour nom, texte et type."""

    def __init__(self) -> None:
        self._n = 0
        self._sos = signal.ellip(6, 0.5, 60, 2_400, fs=MPX_RATE_HZ, output="sos")
        self._zi = np.zeros((self._sos.shape[0], 2), dtype=np.complex128)
        self._phase_dec = 0
        self._sq_prev: Optional[float] = None  # angle deroule du carre (2 x phase)
        self._pending = np.zeros(0, dtype=np.complex128)
        half = int(round(SAMPLES_PER_BIT / 2))
        template = np.concatenate([np.ones(half), -np.ones(int(round(SAMPLES_PER_BIT)) - half)])
        self._mf = template[::-1]
        self._mf_zi = np.zeros(len(self._mf) - 1)
        self._y = np.zeros(0)        # sortie du filtre adapte pas encore consommee
        self._y_start = 0.0          # indice (dans le flux) du premier echantillon de _y
        self._t: Optional[float] = None  # instant du prochain bit, en indice du flux
        self._last_sym = 0
        self._bits = 0               # registre des 26 derniers bits
        self._nbits = 0
        self._expect: Optional[str] = None
        self._missed = 0
        self._group: list[int] = []
        # Etat decode
        self.pi: Optional[int] = None
        self.pty: Optional[int] = None
        self._ps = [" "] * 8
        self._ps_seen = [False] * 4
        self.ps: Optional[str] = None
        self._rt = [" "] * 64
        self._rt_ab: Optional[int] = None
        self.rt: Optional[str] = None
        self.groups = 0
        self.last_group_at: Optional[float] = None

    # --- signal -> symboles -------------------------------------------------
    def process(self, mpx: np.ndarray) -> None:
        if len(mpx) == 0:
            return
        n = (self._n + np.arange(len(mpx))) % 400  # 57 kHz / 400 kHz = 57/400 : periode de 400 echantillons
        self._n = (self._n + len(mpx)) % 400
        x = mpx * np.exp(-2j * np.pi * 57 * n / 400)
        y, self._zi = signal.sosfilt(self._sos, x, zi=self._zi)
        bb = y[self._phase_dec::_DECIM]
        self._phase_dec = (self._phase_dec - len(x)) % _DECIM
        self._pending = np.concatenate([self._pending, bb])
        sub = 625  # 25 ms : la phase tourne peu (ecart ~1 Hz)
        usable = len(self._pending) // sub * sub
        if usable == 0:
            return
        chunk, self._pending = self._pending[:usable], self._pending[usable:]
        real = np.empty(usable)
        for k in range(0, usable, sub):
            z = chunk[k:k + sub]
            a = float(np.angle(np.sum(z * z)))
            if self._sq_prev is not None:  # deroule l'angle du carre d'un bloc au suivant
                a = self._sq_prev + (a - self._sq_prev + np.pi) % (2 * np.pi) - np.pi
            self._sq_prev = a
            real[k:k + sub] = np.real(z * np.exp(-0.5j * a))
        mf, self._mf_zi = signal.lfilter(self._mf, 1.0, real, zi=self._mf_zi)
        self._y = np.concatenate([self._y, mf])
        self._clock()

    def _clock(self) -> None:
        T = SAMPLES_PER_BIT
        if self._t is None:
            # Acquisition : la bonne phase donne |y| maximal en moyenne sur ~100 bits.
            if len(self._y) < 110 * T:
                return
            best = max(range(int(T)), key=lambda o: float(np.mean(np.abs(
                np.interp(o + T * np.arange(100), np.arange(len(self._y)), self._y)))))
            self._t = self._y_start + best
        delta = T / 8
        while self._t + delta + 1 < self._y_start + len(self._y):
            i = self._t - self._y_start
            idx = np.arange(len(self._y))
            early, now, late = np.interp([i - delta, i, i + delta], idx, self._y)
            self._symbol(1 if now > 0 else 0)
            err = (abs(late) - abs(early)) / (abs(now) + 1e-9)
            self._t += T + 0.5 * err  # suivi avance/retard, gain faible
        keep_from = int(self._t - self._y_start - T)  # garde un peu d'historique pour l'interpolation
        if keep_from > 0:
            self._y = self._y[keep_from:]
            self._y_start += keep_from

    # --- symboles -> groupes ---------------------------------------------------
    def _symbol(self, sym: int) -> None:
        bit = sym ^ self._last_sym  # decodage differentiel
        self._last_sym = sym
        self._bits = ((self._bits << 1) | bit) & 0x3FFFFFF
        self._nbits += 1
        if self._expect is None:
            if self._nbits >= 26:
                found = _offset_of(self._bits)
                if found is not None:
                    self._start_block(found)
            return
        if self._nbits < 26:
            return
        found = _offset_of(self._bits)
        wanted = self._expect
        ok = found == wanted or (wanted == "C" and found == "C'")
        if ok:
            self._missed = 0
            self._take(found, self._bits >> 10)  # type: ignore[arg-type]
        else:
            self._missed += 1
            self._group = []
            if self._missed > 10:  # synchro perdue : on recherche bit a bit
                self._expect = None
                return
        self._expect = _NEXT[found if ok else wanted]  # type: ignore[index]
        self._nbits = 0

    def _start_block(self, name: str) -> None:
        self._missed = 0
        self._group = []
        self._take(name, self._bits >> 10)
        self._expect = _NEXT[name]
        self._nbits = 0

    def _take(self, name: str, data: int) -> None:
        if name == "A":
            self._group = [data]
            return
        if not self._group:
            return
        self._group.append(data)
        if name == "D" and len(self._group) == 4:
            self._group_done(*self._group)
            self._group = []

    def _group_done(self, a: int, b: int, c: int, d: int) -> None:
        self.groups += 1
        self.last_group_at = time.time()
        if self.pi is not None and a != self.pi:
            self._reset_texts()  # autre station
        self.pi = a
        self.pty = (b >> 5) & 0x1F
        gtype, version_b = b >> 12, (b >> 11) & 1
        if gtype == 0:
            seg = b & 0x3
            self._ps[seg * 2] = _char(d >> 8)
            self._ps[seg * 2 + 1] = _char(d & 0xFF)
            self._ps_seen[seg] = True
            if all(self._ps_seen):
                self.ps = "".join(self._ps).strip() or None
        elif gtype == 2:
            ab = (b >> 4) & 1
            if self._rt_ab is not None and ab != self._rt_ab:
                self._rt = [" "] * 64  # nouveau texte
            self._rt_ab = ab
            seg = b & 0xF
            chars = [c >> 8, c & 0xFF, d >> 8, d & 0xFF] if not version_b else [d >> 8, d & 0xFF]
            width = len(chars)
            for k, code in enumerate(chars):
                if code == 0x0D:  # fin de texte
                    self._rt[seg * width + k:] = [" "] * (64 - seg * width - k)
                    break
                if seg * width + k < 64:
                    self._rt[seg * width + k] = _char(code)
            text = "".join(self._rt).strip()
            self.rt = " ".join(text.split()) or None

    def _reset_texts(self) -> None:
        self._ps, self._ps_seen, self.ps = [" "] * 8, [False] * 4, None
        self._rt, self._rt_ab, self.rt = [" "] * 64, None, None

    def snapshot(self) -> dict[str, object]:
        return {
            "pi": f"{self.pi:04X}" if self.pi is not None else None,
            "ps": self.ps, "rt": self.rt,
            "pty": PTY_FR[self.pty] if self.pty is not None else None,
            "groups": self.groups,
            "synced": self.last_group_at is not None and time.time() - self.last_group_at < 3,
        }
