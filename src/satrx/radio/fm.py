"""Demodulation FM, bloc par bloc, a partir de l'IQ du HackRF (2 MS/s) vers l'audio 16 kHz.

- "wfm" (FM large, radios FM 88-108 MHz) : canal +/- 110 kHz a 400 kHz, excursion 75 kHz,
  desaccentuation 50 us (norme europeenne), mono, audio limite a 7 kHz par l'echantillonnage ;
  le RDS (nom de la station, texte) est decode au passage.
- "nfm" (FM etroite : PMR446, radioamateurs, VHF marine) : canal +/- 6,25 kHz a 16 kHz,
  excursion 5 kHz, bande voix 300-3000 Hz.

Le discriminateur prend l'angle entre deux echantillons successifs du canal : c'est la
frequence instantanee, donc le son.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import signal

from satrx.radio.am import AUDIO_RATE_HZ, INPUT_RATE_HZ, Mixer, WidebandNoise, _Decimator, snr_db
from satrx.radio.rds import RdsDecoder

MODES = ("nfm", "wfm")


class FmDemodulator:
    def __init__(self, offset_hz: float, mode: str = "nfm", input_rate_hz: int = INPUT_RATE_HZ) -> None:
        if mode not in MODES:
            raise ValueError(f"mode FM inconnu : {mode}")
        self.mode = mode
        self.rds: RdsDecoder | None = None
        self._mix = Mixer(offset_hz, input_rate_hz)
        if mode == "wfm":
            self._stages = [_Decimator(110_000, input_rate_hz, 5, 6)]  # -> 400 kHz
            self._rate = input_rate_hz / 5
            deviation = 75_000
            self._noise = WidebandNoise(self._stages[0].sos, input_rate_hz)
            # Desaccentuation 50 us, puis passe-bas 7 kHz et /25 -> 16 kHz.
            a = math.exp(-1.0 / (self._rate * 50e-6))
            self._deemph = ([1 - a], [1, -a])
            self._deemph_zi = np.zeros(1)
            self._audio = _Decimator(7_000, self._rate, 25, 8, real=True)
            self.rds = RdsDecoder()
        else:
            first = _Decimator(30_000, input_rate_hz, 25, 6)          # -> 80 kHz
            second = _Decimator(6_250, input_rate_hz / 25, 5, 8)      # -> 16 kHz, canal 12,5 kHz
            self._stages = [first, second]
            self._rate = AUDIO_RATE_HZ
            deviation = 5_000
            self._noise = WidebandNoise(second.sos, input_rate_hz / 25)
            self._voice = signal.butter(4, (300, 3000), btype="bandpass", fs=AUDIO_RATE_HZ, output="sos")
            self._voice_zi = np.zeros((self._voice.shape[0], 2))
        self._scale = 1.0 / (2 * math.pi * deviation / self._rate)  # rad/echantillon -> pleine echelle
        self._prev = 0j

    def process(self, iq: np.ndarray) -> tuple[np.ndarray, float]:
        """IQ complexe a 2 MS/s -> (audio float32 a 16 kHz dans [-1, 1], rapport signal/bruit du canal en dB)."""
        dt_s = len(iq) / INPUT_RATE_HZ
        noise = self._noise.update(iq, dt_s)
        channel = self._mix(iq)
        for stage in self._stages:
            channel = stage(channel)
        if len(channel) == 0:
            return np.zeros(0, dtype=np.float32), 0.0
        snr = snr_db(channel, noise)
        previous = np.concatenate([[self._prev], channel[:-1]])
        self._prev = channel[-1]
        audio = np.angle(channel * np.conj(previous)) * self._scale
        if self.rds is not None:
            self.rds.process(audio)  # multiplex complet : la sous-porteuse RDS est a 57 kHz
        if self.mode == "wfm":
            audio, self._deemph_zi = signal.lfilter(*self._deemph, audio, zi=self._deemph_zi)
            audio = self._audio(audio)
        else:
            audio, self._voice_zi = signal.sosfilt(self._voice, audio, zi=self._voice_zi)
        return np.clip(audio * 0.9, -1.0, 1.0).astype(np.float32), snr
