"""Demodulation AM d'un canal aviation, bloc par bloc, a partir de l'IQ du HackRF.

Chaine : decalage en frequence (le HackRF est accorde a cote du canal pour eviter sa
raie au centre) -> filtre + decimation 2 MS/s -> 80 kHz -> filtre canal +/- 4 kHz +
decimation -> 16 kHz -> enveloppe. Diviser l'enveloppe par la porteuse lissee fait
office de commande automatique de gain : un avion lointain sort aussi fort qu'un proche.

Le rapport signal/bruit se mesure contre le bruit de toute la bande recue (2 MHz, dont
presque tous les canaux sont libres) et non contre le canal lui-meme : sinon une emission
continue comme l'ATIS passerait pour du bruit.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
from scipy import signal

INPUT_RATE_HZ = 2_000_000
AUDIO_RATE_HZ = 16_000
_STAGE1 = 25  # 2 MS/s -> 80 kHz
_STAGE2 = 5   # 80 kHz -> 16 kHz
_NOISE_FFT = 4096  # echantillons de bande large analyses par bloc pour le bruit de fond


def _smooth(previous: float, target: float, dt_s: float, tau_s: float) -> float:
    return previous + (target - previous) * (1.0 - math.exp(-dt_s / tau_s))


class _Decimator:
    """Filtre passe-bas (a etat) puis garde un echantillon sur `factor`, sans couture entre blocs."""

    def __init__(self, cutoff_hz: float, rate_hz: float, factor: int, order: int, real: bool = False) -> None:
        self.sos = signal.ellip(order, 0.5, 70, cutoff_hz, fs=rate_hz, output="sos")
        self._zi = np.zeros((self.sos.shape[0], 2), dtype=np.float64 if real else np.complex128)
        self._factor = factor
        self._phase = 0

    def __call__(self, x: np.ndarray) -> np.ndarray:
        if len(x) == 0:  # un tout petit bloc peut ne laisser aucun echantillon apres l'etage precedent
            return x
        y, self._zi = signal.sosfilt(self.sos, x, zi=self._zi)
        out = y[self._phase::self._factor]
        self._phase = (self._phase - len(x)) % self._factor
        return out


class Mixer:
    """Ramene le canal (a offset_hz de la frequence d'accord) a 0 Hz, sans couture entre blocs."""

    def __init__(self, offset_hz: float, input_rate_hz: int = INPUT_RATE_HZ) -> None:
        if input_rate_hz != INPUT_RATE_HZ:
            raise ValueError("le HackRF doit echantillonner a 2 MS/s")
        self._step = -2j * np.pi * offset_hz / input_rate_hz
        self._n = 0

    def __call__(self, iq: np.ndarray) -> np.ndarray:
        n = np.arange(self._n, self._n + len(iq))
        self._n = (self._n + len(iq)) % INPUT_RATE_HZ  # la rotation boucle chaque seconde : offset entier en Hz
        return iq * np.exp(self._step * n)


class WidebandNoise:
    """Puissance du bruit attendue dans un canal, d'apres la mediane du spectre large bande (2 MHz).

    channel_sos / channel_rate_hz : filtre qui definit le canal, pour sa bande equivalente de bruit.
    """

    def __init__(self, channel_sos: np.ndarray, channel_rate_hz: float) -> None:
        _, h = signal.sosfreqz(channel_sos, worN=8192, whole=True, fs=channel_rate_hz)
        self._channel_bw_hz = float(np.mean(np.abs(h) ** 2) * channel_rate_hz)
        self._window = np.hanning(_NOISE_FFT)
        self._noise: Optional[float] = None

    def update(self, iq: np.ndarray, dt_s: float) -> float:
        x = iq[:_NOISE_FFT]
        if len(x) < _NOISE_FFT:
            return self._noise if self._noise is not None else 1e-12
        p = np.abs(np.fft.fft(x * self._window)) ** 2 / np.sum(self._window ** 2)
        # Mediane d'un bruit exponentiel = ln 2 x moyenne ; la plupart des canaux sont libres.
        density = float(np.median(p)) / math.log(2) / INPUT_RATE_HZ
        noise = density * self._channel_bw_hz
        self._noise = noise if self._noise is None else _smooth(self._noise, noise, dt_s, 1.0)
        return self._noise


def snr_db(channel: np.ndarray, noise: float) -> float:
    return float(10 * np.log10(np.mean(np.abs(channel) ** 2) / max(noise, 1e-15)))


class AmDemodulator:
    def __init__(self, offset_hz: float, input_rate_hz: int = INPUT_RATE_HZ) -> None:
        """offset_hz : position du canal par rapport a la frequence d'accord du HackRF."""
        self._mix = Mixer(offset_hz, input_rate_hz)
        self._stage1 = _Decimator(30_000, input_rate_hz, _STAGE1, 6)
        self._stage2 = _Decimator(4_000, input_rate_hz / _STAGE1, _STAGE2, 8)
        self._noise = WidebandNoise(self._stage2.sos, input_rate_hz / _STAGE1)
        self._carrier: Optional[float] = None
        # Bande de la voix en radio aviation (300-3000 Hz) : enleve la porteuse et le sifflement
        # que l'enveloppe du bruit etale jusqu'a 8 kHz.
        self._voice = signal.butter(4, (250, 3000), btype="bandpass", fs=AUDIO_RATE_HZ, output="sos")
        self._voice_zi = np.zeros((self._voice.shape[0], 2))

    def process(self, iq: np.ndarray) -> tuple[np.ndarray, float]:
        """IQ complexe a 2 MS/s -> (audio float32 a 16 kHz dans [-1, 1], rapport signal/bruit du canal en dB)."""
        dt_s = len(iq) / INPUT_RATE_HZ
        noise = self._noise.update(iq, dt_s)
        channel = self._stage2(self._stage1(self._mix(iq)))
        if len(channel) == 0:
            return np.zeros(0, dtype=np.float32), 0.0
        envelope = np.abs(channel)
        snr = snr_db(channel, noise)

        # Porteuse lissee sur ~0,3 s : assez lent pour ne pas suivre la voix elle-meme.
        mean = float(envelope.mean())
        self._carrier = mean if self._carrier is None else _smooth(self._carrier, mean, dt_s, 0.3)
        audio = envelope / max(self._carrier, 1e-9) - 1.0
        out, self._voice_zi = signal.sosfilt(self._voice, audio, zi=self._voice_zi)
        return np.clip(out * 0.9, -1.0, 1.0).astype(np.float32), snr


class NoiseReducer:
    """Reduction du souffle par soustraction spectrale, en continu (fenetres de 32 ms, recouvrement 50 %).

    Le bruit de chaque bande de frequence est estime par le minimum de sa puissance lissee sur
    ~1,5 s : la voix a toujours des pauses, le souffle non. Le gain de chaque bande est ensuite
    reduit d'autant, sans descendre sous un plancher (sinon le bruit restant "gazouille").
    Rend autant d'echantillons qu'il en recoit, avec 16 ms de retard.
    """

    N = 512
    HOP = 256
    _WINDOW_FRAMES = 48  # ~0,77 s par fenetre de minimum ; deux fenetres gardees

    def __init__(self, over: float = 1.6, floor: float = 0.12) -> None:
        self._win = np.sqrt(np.hanning(self.N + 1)[:-1])  # racine de Hann periodique : reconstruction exacte
        self._in = np.zeros(self.N - self.HOP, dtype=np.float64)
        self._ola = np.zeros(self.N, dtype=np.float64)
        self._smooth: Optional[np.ndarray] = None
        self._min_cur: Optional[np.ndarray] = None
        self._min_prev: Optional[np.ndarray] = None
        self._frames = 0
        self._gain_prev: Optional[np.ndarray] = None
        self._over = over
        self._floor = floor

    def _noise(self, power: np.ndarray) -> np.ndarray:
        self._smooth = power if self._smooth is None else 0.8 * self._smooth + 0.2 * power
        self._min_cur = self._smooth.copy() if self._min_cur is None else np.minimum(self._min_cur, self._smooth)
        self._frames += 1
        if self._frames % self._WINDOW_FRAMES == 0:
            self._min_prev, self._min_cur = self._min_cur, self._smooth.copy()
        noise = self._min_cur if self._min_prev is None else np.minimum(self._min_cur, self._min_prev)
        return noise * 1.5  # le minimum sous-estime la moyenne du bruit

    def process(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate([self._in, x.astype(np.float64)])
        out = []
        pos = 0
        while pos + self.N <= len(buf):
            spec = np.fft.rfft(buf[pos:pos + self.N] * self._win)
            power = np.abs(spec) ** 2 + 1e-12
            gain = np.maximum(1.0 - self._over * self._noise(power) / power, self._floor)
            if self._gain_prev is not None:
                gain = 0.5 * gain + 0.5 * self._gain_prev  # adoucit les variations d'une fenetre a l'autre
            self._gain_prev = gain
            self._ola += np.fft.irfft(spec * gain, self.N) * self._win
            out.append(self._ola[:self.HOP].copy())
            self._ola = np.concatenate([self._ola[self.HOP:], np.zeros(self.HOP)])
            pos += self.HOP
        self._in = buf[pos:]
        return (np.concatenate(out) if out else np.zeros(0)).astype(np.float32)


class Squelch:
    """Ouvre le son quand le rapport signal/bruit du canal depasse `threshold_db` (0 = toujours ouvert)."""

    def __init__(self, threshold_db: float = 6.0, hang_s: float = 1.0) -> None:
        self.threshold_db = threshold_db
        self.open = False
        self._hang_s = hang_s
        self._left_s = 0.0

    def update(self, snr_db: float, dt_s: float) -> bool:
        """dt_s : duree du bloc mesure, pour que le comportement ne depende pas de sa taille."""
        if self.threshold_db <= 0:
            self.open = True
            return True
        if snr_db > self.threshold_db:
            self._left_s = self._hang_s  # garde le son ouvert entre deux mots
        else:
            self._left_s = max(0.0, self._left_s - dt_s)
        self.open = self._left_s > 0
        return self.open


class OutputGain:
    """Volume de sortie, en fondu : evite le son hache quand le signal frole le bruit.

    Cible : silencieux ferme -> 0 ; sinon 0,12 sans emission et 1 a partir de +10 dB de
    rapport signal/bruit (le gain automatique sortirait sinon le souffle aussi fort qu'une
    voix). Monte en ~50 ms, redescend en ~0,8 s, avec une rampe dans chaque bloc.
    """

    def __init__(self) -> None:
        self.value = 0.0

    @staticmethod
    def target(snr_db: float, is_open: bool) -> float:
        if not is_open:
            return 0.0
        return min(1.0, max(0.12, snr_db / 10.0))

    def apply(self, audio: np.ndarray, snr_db: float, is_open: bool) -> np.ndarray:
        if len(audio) == 0:
            return audio
        dt_s = len(audio) / AUDIO_RATE_HZ
        goal = self.target(snr_db, is_open)
        new = _smooth(self.value, goal, dt_s, 0.05 if goal > self.value else 0.8)
        ramp = np.linspace(self.value, new, len(audio), dtype=np.float32)
        self.value = new
        return audio * ramp
