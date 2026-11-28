import os

from satrx.adsb.crc import fix_single_bit
from satrx.adsb.receiver import CrlfUndo, FrameDecoder

_KLM = bytes.fromhex("8D4840D6202CC371C32CE0576098")


def _windows_text_mode(data: bytes) -> bytes:
    return data.replace(b"\n", b"\r\n")


def _flip(msg: bytes, bit: int) -> bytes:
    b = bytearray(msg)
    b[bit // 8] ^= 0x80 >> (bit % 8)
    return bytes(b)


def test_crlf_undo_restores_stream_split_anywhere():
    original = os.urandom(20_000) + b"\r\n\r\r\n\n"
    mangled = _windows_text_mode(original)
    for step in (1, 7, 4096):
        undo = CrlfUndo()
        out = b"".join(undo.feed(mangled[k:k + step]) for k in range(0, len(mangled), step))
        assert out == original


def test_crlf_undo_keeps_trailing_cr_for_next_block():
    undo = CrlfUndo()
    assert undo.feed(b"ab\r") == b"ab"
    assert undo.feed(b"\ncd") == b"\ncd"


def test_fix_single_bit_repairs_any_bit_after_df():
    for bit in range(5, 112):
        assert fix_single_bit(_flip(_KLM, bit)) == _KLM


def test_fix_single_bit_never_returns_original_for_two_errors():
    assert fix_single_bit(_flip(_flip(_KLM, 20), 60)) != _KLM


def test_frame_decoder_accepts_correction_only_for_known_aircraft():
    dec = FrameDecoder()
    damaged = _flip(_KLM, 40)
    assert dec.decode(damaged) is None          # adresse jamais vue proprement
    assert dec.decode(_KLM).icao == "4840D6"
    assert dec.decode(damaged).callsign == "KLM1023"
    assert dec.corrected == 1
