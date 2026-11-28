"""CRC-24 Mode S (polynome 0xFFF409)."""
from __future__ import annotations

_GENERATOR = 0x1FFF409  # x^24 + ... (25 bits)


def remainder(message: bytes) -> int:
    """Reste de la division du message entier par le generateur (0 = message intact).

    Pour DF17/DF18 la parite est un CRC pur : un message correct donne 0.
    """
    nbits = len(message) * 8
    value = int.from_bytes(message, "big")
    for shift in range(nbits - 25, -1, -1):
        if value >> (shift + 24) & 1:
            value ^= _GENERATOR << shift
    return value & 0xFFFFFF


def is_valid(message: bytes) -> bool:
    return remainder(message) == 0


def _single_bit_syndromes() -> dict[int, int]:
    """Reste produit par une erreur sur chaque bit d'un message long (hors champ DF)."""
    table = {}
    for bit in range(5, 112):
        error = bytearray(14)
        error[bit // 8] |= 0x80 >> (bit % 8)
        table[remainder(bytes(error))] = bit
    return table


_SYNDROMES = _single_bit_syndromes()


def fix_single_bit(message: bytes) -> bytes | None:
    """Message long corrige d'un bit faux, ou None si une seule erreur ne l'explique pas.

    Le champ DF (5 premiers bits) n'est jamais corrige : c'est lui qui a fait garder la trame.
    """
    if len(message) != 14:
        return None
    bit = _SYNDROMES.get(remainder(message))
    if bit is None:
        return None
    fixed = bytearray(message)
    fixed[bit // 8] ^= 0x80 >> (bit % 8)
    return bytes(fixed)
