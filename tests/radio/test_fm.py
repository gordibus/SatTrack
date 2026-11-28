import numpy as np
import pytest

from satrx.radio.am import AUDIO_RATE_HZ, INPUT_RATE_HZ
from satrx.radio.fm import FmDemodulator


def _fm_signal(offset_hz, tone_hz, deviation_hz, seconds, noise=0.01):
    n = np.arange(int(INPUT_RATE_HZ * seconds))
    t = n / INPUT_RATE_HZ
    phase = 2 * np.pi * offset_hz * t + (deviation_hz / tone_hz) * np.sin(2 * np.pi * tone_hz * t)
    rng = np.random.default_rng(4)
    return 0.3 * np.exp(1j * phase) + noise * (rng.normal(size=len(n)) + 1j * rng.normal(size=len(n))) / np.sqrt(2)


def _run(demod, iq, block=65_536):
    out, snrs = [], []
    for k in range(0, len(iq), block):
        a, s = demod.process(iq[k:k + block])
        out.append(a)
        snrs.append(s)
    return np.concatenate(out), snrs


@pytest.mark.parametrize("mode,deviation", [("nfm", 3_000), ("wfm", 50_000)])
def test_recovers_tone(mode, deviation):
    audio, snrs = _run(FmDemodulator(-250_000, mode), _fm_signal(-250_000, 1_000, deviation, 1.0))
    assert abs(len(audio) - AUDIO_RATE_HZ) <= 30
    tail = audio[AUDIO_RATE_HZ // 4:]
    spectrum = np.abs(np.fft.rfft(tail * np.hanning(len(tail))))
    freqs = np.fft.rfftfreq(len(tail), 1 / AUDIO_RATE_HZ)
    assert abs(freqs[np.argmax(spectrum[5:]) + 5] - 1_000) < 20
    assert 0.3 < np.max(np.abs(tail)) <= 1.0
    assert min(snrs[3:]) > 20


@pytest.mark.parametrize("mode", ["nfm", "wfm"])
def test_snr_is_about_zero_db_on_noise(mode):
    rng = np.random.default_rng(5)
    noise = 0.05 * (rng.normal(size=INPUT_RATE_HZ // 2) + 1j * rng.normal(size=INPUT_RATE_HZ // 2)) / np.sqrt(2)
    _, snrs = _run(FmDemodulator(-250_000, mode), noise)
    assert abs(np.median(snrs[3:])) < 1.5


def test_nfm_rejects_neighbour_channel():
    _, on = _run(FmDemodulator(-250_000, "nfm"), _fm_signal(-250_000, 1_000, 3_000, 0.3))
    _, beside = _run(FmDemodulator(-250_000, "nfm"), _fm_signal(-250_000 + 25_000, 1_000, 3_000, 0.3))
    assert on[-1] - beside[-1] > 30


def test_unknown_mode():
    with pytest.raises(ValueError):
        FmDemodulator(0, "ssb")
