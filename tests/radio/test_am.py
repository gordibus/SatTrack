import numpy as np

from satrx.radio.am import AUDIO_RATE_HZ, INPUT_RATE_HZ, AmDemodulator, NoiseReducer, OutputGain, Squelch


def _noise(n: int, sigma: float, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return sigma * (rng.normal(size=n) + 1j * rng.normal(size=n)) / np.sqrt(2)


def _am_signal(offset_hz: float, tone_hz: float, seconds: float, amplitude: float = 0.2, depth: float = 0.6,
               noise: float = 0.01) -> np.ndarray:
    n = np.arange(int(INPUT_RATE_HZ * seconds))
    t = n / INPUT_RATE_HZ
    env = amplitude * (1 + depth * np.sin(2 * np.pi * tone_hz * t))
    return env * np.exp(2j * np.pi * offset_hz * t) + _noise(len(n), noise)


def _run(demod, iq, block):
    out, snrs = [], []
    for k in range(0, len(iq), block):
        a, snr = demod.process(iq[k:k + block])
        out.append(a)
        snrs.append(snr)
    return np.concatenate(out), snrs


def test_recovers_tone_whatever_the_block_size():
    iq = _am_signal(-250_000, 1_000, 1.0)
    for block in (65_536, 33_333):
        audio, _ = _run(AmDemodulator(-250_000), iq, block)
        assert abs(len(audio) - AUDIO_RATE_HZ) <= 2
        tail = audio[AUDIO_RATE_HZ // 2:]  # apres la mise en route du gain automatique
        spectrum = np.abs(np.fft.rfft(tail * np.hanning(len(tail))))
        freqs = np.fft.rfftfreq(len(tail), 1 / AUDIO_RATE_HZ)
        assert abs(freqs[np.argmax(spectrum[5:]) + 5] - 1_000) < 20
        assert 0.2 < np.max(np.abs(tail)) <= 1.0


def test_snr_is_zero_db_on_pure_noise():
    _, snrs = _run(AmDemodulator(-250_000), _noise(INPUT_RATE_HZ // 2, 0.05), 65_536)
    assert abs(np.median(snrs[3:])) < 1.5


def test_snr_of_continuous_carrier_stays_high():
    # Emission continue (ATIS) : elle ne doit pas devenir le "bruit de fond" au bout d'un moment.
    _, snrs = _run(AmDemodulator(-250_000), _am_signal(-250_000, 800, 2.0, amplitude=0.05, noise=0.02), 65_536)
    assert min(snrs[-10:]) > 15
    assert abs(np.mean(snrs[5:15]) - np.mean(snrs[-10:])) < 1.0


def test_rejects_neighbour_channel():
    on = _run(AmDemodulator(-250_000), _am_signal(-250_000, 1_000, 0.3), 65_536)[1][-1]
    beside = _run(AmDemodulator(-250_000), _am_signal(-250_000 + 25_000, 1_000, 0.3), 65_536)[1][-1]
    assert on - beside > 30
    assert beside < 3


def test_noise_only_is_kept_out_of_the_voice_band_edges():
    audio, _ = _run(AmDemodulator(-250_000), _noise(INPUT_RATE_HZ, 0.05, seed=2), 65_536)
    tail = audio[AUDIO_RATE_HZ // 4:]
    spectrum = np.abs(np.fft.rfft(tail)) ** 2
    freqs = np.fft.rfftfreq(len(tail), 1 / AUDIO_RATE_HZ)
    voice = spectrum[(freqs > 300) & (freqs < 3000)].mean()
    hiss = spectrum[freqs > 4500].mean()
    assert 10 * np.log10(voice / hiss) > 20


def test_squelch_opens_on_signal_and_closes_after_hang():
    sq = Squelch(threshold_db=6, hang_s=0.1)
    for _ in range(10):
        assert not sq.update(1.0, 0.033)
    assert sq.update(15.0, 0.033)
    assert sq.update(1.0, 0.05)       # pause entre deux mots : reste ouvert
    assert not sq.update(1.0, 0.06)


def test_squelch_zero_means_always_open():
    assert Squelch(threshold_db=0).update(-5.0, 0.03)


def test_output_gain_ramps_without_jumps():
    g = OutputGain()
    ones = np.ones(512, dtype=np.float32)
    first = g.apply(ones, 20.0, True)
    assert first[0] == 0.0 and first[-1] > 0.4          # monte en fondu, pas d'un coup
    for _ in range(10):
        loud = g.apply(ones, 20.0, True)
    assert loud[-1] > 0.99
    quiet = g.apply(ones, 0.0, True)                     # plus d'emission : redescend lentement
    assert np.all(np.diff(quiet) <= 0) and quiet[-1] > 0.9
    assert np.max(np.abs(np.diff(np.concatenate([loud, quiet])))) < 0.05


def test_output_gain_targets():
    assert OutputGain.target(0.0, True) == 0.12
    assert OutputGain.target(5.0, True) == 0.5
    assert OutputGain.target(30.0, True) == 1.0
    assert OutputGain.target(30.0, False) == 0.0


def test_noise_reducer_keeps_length_and_lowers_hiss_under_a_tone():
    rng = np.random.default_rng(3)
    t = np.arange(AUDIO_RATE_HZ * 4) / AUDIO_RATE_HZ
    tone = 0.3 * np.sin(2 * np.pi * 1000 * t) * (np.sin(2 * np.pi * 0.5 * t) > 0)  # parole hachee : des pauses
    hiss = 0.05 * rng.normal(size=len(t))
    nr = NoiseReducer()
    out = np.concatenate([nr.process((tone + hiss)[k:k + 517]) for k in range(0, len(t), 517)])
    assert abs(len(out) - len(t)) < NoiseReducer.N
    delay = NoiseReducer.N - NoiseReducer.HOP
    clean = out[AUDIO_RATE_HZ * 2:AUDIO_RATE_HZ * 3]
    ref_tone = tone[AUDIO_RATE_HZ * 2 - delay:AUDIO_RATE_HZ * 3 - delay]
    before = np.mean(hiss[AUDIO_RATE_HZ * 2:AUDIO_RATE_HZ * 3] ** 2)
    after = np.mean((clean - ref_tone) ** 2)
    assert 10 * np.log10(before / after) > 5
