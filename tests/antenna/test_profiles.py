import json

import pytest

from satrx.antenna.profiles import BUILTIN, AntennaStore, suitability


def test_out_of_band_is_refused_with_the_band_in_the_reason() -> None:
    yagi = next(a for a in BUILTIN if a.id == "yagi_868")
    assert suitability(yagi, 869_525_000).ok
    s = suitability(yagi, 137_900_000)
    assert not s.ok and "806–896 MHz" in s.reason


def test_no_antenna_or_no_frequency() -> None:
    assert not suitability(None, 137_900_000).ok
    assert suitability(BUILTIN[0], None).ok


def test_store_connect_add_remove(tmp_path) -> None:
    store = AntennaStore(tmp_path / "antennas.json")
    assert store.connected() is None
    assert [a.id for a in store.list()] == [a.id for a in BUILTIN]
    store.connect("omni_4g")
    assert store.connected().id == "omni_4g"
    a = store.add("QFH maison", 136, 138.5, False, 3, "toit")
    assert a.id == "qfh_maison" and not a.builtin
    assert store.add("QFH maison", 136, 138, False).id == "qfh_maison_2"
    store.connect(a.id)
    store.remove(a.id)
    assert store.connected() is None  # l'antenne branchee a ete supprimee
    store.remove("yagi_868")          # une antenne fournie est seulement masquee
    assert "yagi_868" not in [x.id for x in store.list()]
    with pytest.raises(KeyError):
        store.connect("yagi_868")
    with pytest.raises(KeyError):
        store.remove("inconnue")


@pytest.mark.parametrize("args", [("", 100, 200, False), ("x", 200, 100, False), ("x", 0, 10, False), ("x", 1, 2, False, 99)])
def test_add_rejects_bad_values(tmp_path, args) -> None:
    with pytest.raises(ValueError):
        AntennaStore(tmp_path / "a.json").add(*args)


def test_damaged_file_falls_back_to_builtins(tmp_path) -> None:
    p = tmp_path / "antennas.json"
    p.write_text("{pas du json", encoding="utf-8")
    assert len(AntennaStore(p).list()) == len(BUILTIN)
    p.write_text(json.dumps({"custom": [{"id": "x"}], "connected": "x"}), encoding="utf-8")
    store = AntennaStore(p)
    assert len(store.list()) == len(BUILTIN) and store.connected() is None
