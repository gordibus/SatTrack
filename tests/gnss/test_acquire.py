"""Acquisition GPS : codes C/A et satellites synthetiques noyes dans le bruit."""
import numpy as np

from satrx.gnss.acquire import CHIP_RATE_HZ, L1_HZ, PRNS, acquire, ca_code

FS = 4_000_000.0


def test_ca_code_matches_the_specification() -> None:
    # Les 10 premieres bribes de chaque PRN sont tabulees en octal dans IS-GPS-200.
    for prn, octal in {1: 0o1440, 2: 0o1620, 3: 0o1710, 7: 0o1131, 8: 0o1454, 19: 0o1633}.items():
        bits = "".join("1" if c == -1 else "0" for c in ca_code(prn)[:10])
        assert int(bits, 2) == octal, prn


def test_codes_are_balanced_and_nearly_orthogonal() -> None:
    a, b = ca_code(5).astype(int), ca_code(17).astype(int)
    assert abs(int(a.sum())) == 1
    assert abs(int(np.dot(a, b))) <= 65
    assert int(np.dot(a, a)) == 1023
    assert len(PRNS) == 32


def signal(prn: int, doppler: float, phase_chips: float, cn0_db: float, seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * FS)) / FS
    chips = (t * CHIP_RATE_HZ * (1 + doppler / L1_HZ) + phase_chips).astype(np.int64) % 1023
    amp = np.sqrt(10 ** (cn0_db / 10) / FS)  # bruit de variance 1 par echantillon
    return amp * ca_code(prn)[chips] * np.exp(2j * np.pi * doppler * t)


def test_finds_the_right_satellites_and_dopplers() -> None:
    rng = np.random.default_rng(4)
    secs = 0.3
    n = int(secs * FS)
    x = signal(7, 2300.0, 100.2, 42, secs) + signal(19, -4100.0, 611.7, 38, secs)
    x = x + (rng.standard_normal(n) + 1j * rng.standard_normal(n)) / np.sqrt(2)
    found = {s.prn: s for s in acquire(x.astype(np.complex64), FS, doppler_span_hz=5000)}
    assert set(found) == {7, 19}
    assert abs(found[7].doppler_hz - 2300) <= 300 and abs(found[19].doppler_hz + 4100) <= 300
    assert abs(found[7].cn0_db_hz - 42) < 3.5 and abs(found[19].cn0_db_hz - 38) < 3.5
    # Debut du code : (1023 - phase) bribes apres le debut de la milliseconde.
    assert abs(found[7].code_phase_ms - (1023 - 100.2) / 1023) < 0.002


def test_noise_alone_finds_nothing() -> None:
    rng = np.random.default_rng(8)
    n = int(0.2 * FS)
    x = ((rng.standard_normal(n) + 1j * rng.standard_normal(n)) / np.sqrt(2)).astype(np.complex64)
    assert acquire(x, FS, doppler_span_hz=3000) == []


def test_deep_search_finds_a_weak_satellite_and_rejects_another_code() -> None:
    from satrx.gnss.acquire import acquire_deep

    rng = np.random.default_rng(11)
    secs = 1.0
    n = int(secs * FS)
    x = signal(13, 1730.0, 480.3, 30, secs)  # 30 dB-Hz : invisible avec 1 ms d'integration
    x = (x + (rng.standard_normal(n) + 1j * rng.standard_normal(n)) / np.sqrt(2)).astype(np.complex64)
    hit, _ = acquire_deep(x, FS, 13, doppler_center_hz=1500.0, doppler_span_hz=1000.0)
    assert hit.snr > 8 and abs(hit.doppler_hz - 1730) <= 60
    assert abs(hit.cn0_db_hz - 30) < 3.5
    miss, _ = acquire_deep(x, FS, 14, doppler_center_hz=1500.0, doppler_span_hz=1000.0)
    assert miss.snr < 6.5
