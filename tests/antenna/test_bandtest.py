import numpy as np

from satrx.antenna.bandtest import REFERENCE_BANDS, analyse


def spectrum(levels: dict[str, float], floor: float = -70.0) -> tuple[np.ndarray, np.ndarray]:
    f = np.arange(80.5, 2700, 1.0)
    p = np.full(len(f), floor)
    for b in REFERENCE_BANDS:
        if b.key in levels:
            p[(f >= b.lo_mhz) & (f <= b.hi_mhz)] += levels[b.key]
    return f, p


def test_strong_weak_and_absent_bands() -> None:
    res = {r["key"]: r for r in analyse(*spectrum({"fm": 30, "4g800": 9, "wifi": 20}))}
    assert res["fm"]["verdict"] == "bon" and abs(res["fm"]["level_db"] - 30) < 0.5
    assert res["4g800"]["verdict"] == "faible"
    assert res["wifi"]["verdict"] == "bon"
    assert res["tnt"]["verdict"] == "rien" and abs(res["tnt"]["level_db"]) < 0.5
    assert len(res) == len(REFERENCE_BANDS)


def test_floor_is_local_not_global() -> None:
    # Le plancher du HackRF monte avec la frequence : une bande haute sans signal ne doit pas paraitre recue.
    f, p = spectrum({})
    p += (f - 80) / 2620 * 25
    assert all(r["verdict"] == "rien" for r in analyse(f, p))


def test_empty_sweep() -> None:
    assert analyse(np.zeros(0), np.zeros(0)) == []
