import numpy as np

from satrx.radio.am import INPUT_RATE_HZ
from satrx.radio.fm import FmDemodulator
from satrx.radio.rds import BIT_RATE_HZ, MPX_RATE_HZ, OFFSETS, RdsDecoder, _offset_of, block

PI = 0xF201


def _groups(ps: str, rt: str, pty: int = 10) -> list[int]:
    """Blocs de 26 bits : 4 groupes 0A (nom) puis 4 groupes 2A (texte)."""
    out = []
    for seg in range(4):
        b = (0 << 12) | (pty << 5) | seg
        d = ord(ps[seg * 2]) << 8 | ord(ps[seg * 2 + 1])
        out += [block(PI, "A"), block(b, "B"), block(0xE0CD, "C"), block(d, "D")]
    rt = rt.ljust(16)
    for seg in range(4):
        b = (2 << 12) | (pty << 5) | seg
        c = ord(rt[seg * 4]) << 8 | ord(rt[seg * 4 + 1])
        d = ord(rt[seg * 4 + 2]) << 8 | ord(rt[seg * 4 + 3])
        out += [block(PI, "A"), block(b, "B"), block(c, "C"), block(d, "D")]
    return out


def _rds_baseband(rate: float, seconds: float, ps: str, rt: str) -> np.ndarray:
    words = _groups(ps, rt)
    bits = [(w >> (25 - k)) & 1 for w in words for k in range(26)]
    n_bits = int(seconds * BIT_RATE_HZ) + 2
    bits = (bits * (n_bits // len(bits) + 1))[:n_bits]
    diff, prev = [], 0
    for c in bits:
        prev ^= c  # codage differentiel
        diff.append(prev)
    t = np.arange(int(rate * seconds)) / rate
    pos = t * BIT_RATE_HZ
    sym = 2 * np.array(diff)[pos.astype(int)] - 1
    return np.where(pos % 1 < 0.5, sym, -sym).astype(float)  # biphase


def _mpx(rate: float, seconds: float, ps: str, rt: str, phase: float = 0.7) -> np.ndarray:
    t = np.arange(int(rate * seconds)) / rate
    rds = _rds_baseband(rate, seconds, ps, rt)
    return (0.6 * np.sin(2 * np.pi * 1000 * t) + 0.1 * np.cos(2 * np.pi * 19_000 * t)
            + 0.05 * rds * np.cos(2 * np.pi * 57_000 * t + phase))


def test_offsets_are_recognised_and_errors_rejected():
    for name in OFFSETS:
        assert _offset_of(block(0x1234, name)) == name
    assert _offset_of(block(0x1234, "B") ^ (1 << 13)) is None


def test_decodes_name_text_and_type_from_multiplex():
    dec = RdsDecoder()
    mpx = _mpx(MPX_RATE_HZ, 2.0, "TEST FM ", "BONJOUR SATRX")
    for k in range(0, len(mpx), 40_000):
        dec.process(mpx[k:k + 40_000])
    snap = dec.snapshot()
    assert snap["ps"] == "TEST FM"
    assert snap["rt"] == "BONJOUR SATRX"
    assert snap["pi"] == "F201" and snap["pty"] == "Pop"


def test_full_fm_chain_gives_station_name():
    rate = INPUT_RATE_HZ
    mpx = _mpx(rate, 1.6, "SATRX   ", "ESSAI")
    t = np.arange(len(mpx)) / rate
    iq = 0.3 * np.exp(1j * (2 * np.pi * -250_000 * t + 2 * np.pi * 75_000 * np.cumsum(mpx) / rate))
    demod = FmDemodulator(-250_000, "wfm")
    for k in range(0, len(iq), 65_536):
        demod.process(iq[k:k + 65_536])
    assert demod.rds is not None and demod.rds.snapshot()["ps"] == "SATRX"
