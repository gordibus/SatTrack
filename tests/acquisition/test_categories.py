from pathlib import Path

import pytest

from satrx.acquisition.categories import (
    CATEGORIES,
    DEFAULT_CATEGORY,
    category_of,
    decoder_for,
    load_overrides,
    save_overrides,
)


def test_categorie_par_defaut() -> None:
    assert category_of(57166) == "meteo"
    assert category_of(25544) == "station"
    assert category_of(123456) == DEFAULT_CATEGORY


def test_reglage_utilisateur_prioritaire() -> None:
    assert category_of(25544, {25544: "amateur"}) == "amateur"


def test_decodeur_selon_categorie_et_modulation() -> None:
    assert decoder_for("meteo", "LRPT") == "lrpt"
    assert decoder_for("meteo", "lrpt") == "lrpt"
    assert decoder_for("meteo", "APT") is None
    assert decoder_for("amateur", "LRPT") is None
    assert decoder_for("meteo", None) is None
    assert decoder_for("inconnue", "LRPT") is None


def test_aller_retour_fichier(tmp_path: Path) -> None:
    path = tmp_path / "categories.json"
    save_overrides(path, {25544: "amateur", 57166: "meteo"})
    assert load_overrides(path) == {25544: "amateur", 57166: "meteo"}


def test_fichier_absent_ou_invalide(tmp_path: Path) -> None:
    assert load_overrides(tmp_path / "absent.json") == {}
    bad = tmp_path / "bad.json"
    bad.write_text("pas du json", encoding="utf-8")
    assert load_overrides(bad) == {}


def test_categorie_inconnue_refusee(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        save_overrides(tmp_path / "c.json", {1: "nimporte"})
    assert set(CATEGORIES) >= {"meteo", "amateur", "station", "autre"}
