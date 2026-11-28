import numpy as np

from satrx.adsb.decode import parse
from satrx.adsb.demod import StreamDemodulator, find_messages, magnitude

MSG = bytes.fromhex("8D4840D6202CC371C32CE0576098")


def _modulate(msg: bytes, amplitude: float = 60.0) -> np.ndarray:
    """Magnitude a 2 MS/s : preambule puis bits PPM (1 = impulsion dans le premier demi-bit)."""
    pre = np.zeros(16)
    pre[[0, 2, 7, 9]] = 1.0
    bits = np.unpackbits(np.frombuffer(msg, dtype=np.uint8))
    data = np.ravel([[1.0, 0.0] if b else [0.0, 1.0] for b in bits])
    return np.concatenate([pre, data]) * amplitude


def _to_iq(mag: np.ndarray, noise: float, rng: np.random.Generator) -> np.ndarray:
    phase = rng.uniform(0, 2 * np.pi, len(mag))
    i = mag * np.cos(phase) + rng.normal(0, noise, len(mag))
    q = mag * np.sin(phase) + rng.normal(0, noise, len(mag))
    return np.clip(np.ravel(np.column_stack([i, q])), -127, 127).astype(np.int8)


def test_magnitude() -> None:
    iq = np.array([3, 4, -6, 8], dtype=np.int8)
    assert np.allclose(magnitude(iq), [5.0, 10.0])


def test_message_retrouve_dans_le_bruit() -> None:
    rng = np.random.default_rng(1)
    mag = np.concatenate([np.zeros(500), _modulate(MSG), np.zeros(500)])
    iq = _to_iq(mag, noise=4.0, rng=rng)
    found = find_messages(magnitude(iq))
    assert [f for _, f in found] == [MSG]
    assert parse(found[0][1]).callsign == "KLM1023"


def test_flux_coupe_au_milieu_d_un_message() -> None:
    rng = np.random.default_rng(2)
    mag = np.concatenate([np.zeros(300), _modulate(MSG), np.zeros(300), _modulate(MSG), np.zeros(300)])
    iq = _to_iq(mag, noise=3.0, rng=rng)
    cut = 2 * 400  # coupe dans le premier message (2 octets par echantillon)
    demod = StreamDemodulator()
    got = demod.feed(iq[:cut]) + demod.feed(iq[cut:])
    assert got == [MSG, MSG]
