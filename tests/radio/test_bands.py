import numpy as np
import pytest

from satrx.radio.bands import BANDS, band, custom_band, find_active


def _sweep(b, peaks, bin_hz=None):
    bin_hz = bin_hz or b.bin_hz
    f = np.arange(b.lo_hz, b.hi_hz, bin_hz, dtype=float)
    p = np.full(len(f), -70.0)
    for fc, width, level in peaks:
        p[np.abs(f - fc) <= width / 2] = level
    return f, p


def test_fm_station_counted_once_on_the_100k_grid():
    b = band("fm")
    f, p = _sweep(b, [(98_000_000, 180_000, -40.0), (101_100_000, 180_000, -50.0)])
    floor, active = find_active(f, p, b)
    assert floor == -70.0
    assert [a["freq_hz"] for a in active] == [98_000_000, 101_100_000]
    assert active[0]["above_floor_db"] == 30.0


def test_weak_peaks_and_known_spurs_are_ignored():
    b = band("aviation")
    f, p = _sweep(b, [(119_250_000, 6_000, -65.0), (120_000_000, 6_000, -40.0), (124_350_000, 6_000, -50.0)])
    _, active = find_active(f, p, b, skip_hz=(120_000_000,))
    assert [a["freq_hz"] for a in active] == [124_350_000]


def test_pmr446_uses_its_own_channel_grid():
    b = band("pmr446")
    f, p = _sweep(b, [(446_031_250, 6_000, -45.0)], bin_hz=2_000)
    _, active = find_active(f, p, b)
    assert [a["freq_hz"] for a in active] == [446_031_250]


def test_custom_band_validation():
    assert custom_band(150_000_000, 152_000_000, "nfm").grid_hz == 12_500
    with pytest.raises(ValueError):
        custom_band(152_000_000, 150_000_000, "nfm")
    with pytest.raises(ValueError):
        custom_band(100_000_000, 400_000_000, "am")
    with pytest.raises(ValueError):
        custom_band(150_000_000, 152_000_000, "ssb")


def test_band_keys_are_unique():
    assert len({b.key for b in BANDS}) == len(BANDS)
