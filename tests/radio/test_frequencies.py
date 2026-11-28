import json

import pytest

from satrx.radio.frequencies import FrequencyStore, parse_frequency


def test_parse_frequency_converts_airband_channel_names_only():
    assert parse_frequency("119,255") == 119_250_000
    assert parse_frequency("121.610") == 121_608_333
    assert parse_frequency("145.500") == 145_500_000      # hors bande aviation : frequence exacte
    assert parse_frequency("119.270") == 119_270_000      # pas un nom de canal : frequence exacte
    with pytest.raises(ValueError):
        parse_frequency("abc")
    with pytest.raises(ValueError):
        parse_frequency("0.5")


def test_builtin_set_is_created_and_read_only(tmp_path):
    store = FrequencyStore(tmp_path)
    sets = store.list()
    assert sets[0].id == "lfpg" and sets[0].builtin
    assert (tmp_path / "lfpg.json").exists()
    with pytest.raises(PermissionError):
        store.add_entry("lfpg", "122.800", "autre", "x")
    with pytest.raises(PermissionError):
        store.delete("lfpg")
    (tmp_path / "lfpg.json").unlink()
    assert store.get("lfpg").builtin   # recree s'il a ete supprime


def test_user_set_lifecycle_is_saved_to_disk(tmp_path):
    store = FrequencyStore(tmp_path)
    s = store.create("Mes fréquences", airport_lat=48.97, airport_lon=2.44)
    assert s.id == "mes-frequences"
    e = store.add_entry(s.id, "118,700", "tour", "Tour Le Bourget")
    with pytest.raises(ValueError):
        store.add_entry(s.id, "118.700", "tour", "doublon")
    saved = json.loads((tmp_path / "mes-frequences.json").read_text(encoding="utf-8"))
    assert saved["entries"][0]["channel"] == "118,700" and saved["airport"]["lat"] == 48.97
    assert FrequencyStore(tmp_path).get(s.id).entries[0].freq_hz == 118_700_000
    store.delete_entry(s.id, e.id)
    assert store.get(s.id).entries == []
    store.delete(s.id)
    with pytest.raises(KeyError):
        store.get(s.id)


def test_import_validates_and_never_overwrites(tmp_path):
    store = FrequencyStore(tmp_path)
    with pytest.raises(ValueError, match="n° 2"):
        store.import_set({"name": "X", "entries": [{"channel": "122.8"}, {"channel": "zzz"}]})
    a = store.import_set({"id": "lfpg", "name": "Paris-Charles de Gaulle", "builtin": True,
                          "entries": [{"channel": "122.800", "role": "inconnu"}]})
    assert a.id != "lfpg" and not a.builtin
    assert a.entries[0].role == "autre" and a.entries[0].label == "122.800"
    assert store.get("lfpg").builtin and len(store.get("lfpg").entries) > 10


def test_duplicate_builtin_gives_editable_copy(tmp_path):
    store = FrequencyStore(tmp_path)
    copy = store.duplicate("lfpg")
    assert not copy.builtin and copy.name.endswith("(copie)")
    store.add_entry(copy.id, "122.800", "autre", "Auto-information")
    assert len(store.get(copy.id).entries) == len(store.get("lfpg").entries) + 1


def test_entries_carry_a_mode_defaulting_to_am(tmp_path):
    store = FrequencyStore(tmp_path)
    s = store.create("Radios")
    e = store.add_entry(s.id, "105.1", "autre", "FIP", mode="wfm")
    assert e.mode == "wfm" and e.freq_hz == 105_100_000
    assert store.get("lfpg").entries[0].mode == "am"
    with pytest.raises(ValueError, match="mode"):
        store.add_entry(s.id, "446.00625", "autre", "PMR 1", mode="ssb")
    assert store.add_entry(s.id, "446,00625", "autre", "PMR 1", mode="nfm").freq_hz == 446_006_250
