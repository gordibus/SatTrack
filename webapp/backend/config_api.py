"""Onglet Config : lecture et enregistrement de data/config.json (format AppConfig du TUI).

Contrairement au TUI, chaque valeur est verifiee (type et plage) avant
l'enregistrement, et rien n'est ecrit si une seule valeur est invalide.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

from satrx.tui.models import AppConfig, load_config, save_config

# cle -> (type, min, max) ; None = pas de borne
FIELDS: dict[str, tuple[type, Any, Any]] = {
    "station_name": (str, None, None),
    "latitude_deg": (float, -90.0, 90.0),
    "longitude_deg": (float, -180.0, 180.0),
    "elevation_m": (float, -500.0, 9000.0),
    "default_lna_gain_db": (float, 0.0, 40.0),
    "default_vga_gain_db": (float, 0.0, 62.0),
    "default_amplifier": (bool, None, None),
    "default_sample_rate_msps": (float, 2.0, 20.0),
    "ppm_correction": (int, -500, 500),
    "tle_refresh_hours": (int, 1, 720),
    "raw_dir": (str, None, None),
    "processed_dir": (str, None, None),
    "rotator_port": (str, None, None),
}


def make_router(config_path: Path) -> APIRouter:
    r = APIRouter(prefix="/api/config")

    @r.get("")
    def get() -> dict[str, Any]:
        return {"config": load_config(config_path).to_dict(), "defaults": AppConfig().to_dict()}

    @r.put("")
    def put(body: dict[str, Any]) -> dict[str, Any]:
        cfg = load_config(config_path)
        errors: dict[str, str] = {}
        values: dict[str, Any] = {}
        for key, (kind, lo, hi) in FIELDS.items():
            if key not in body:
                continue
            raw = body[key]
            try:
                if kind is bool:
                    if not isinstance(raw, bool):
                        raise ValueError("vrai ou faux attendu")
                    value: Any = raw
                elif kind is str:
                    value = str(raw).strip()
                    if key == "station_name" and not value:
                        raise ValueError("ne doit pas être vide")
                else:
                    value = kind(raw)
                    if kind is int and isinstance(raw, float) and not raw.is_integer():
                        raise ValueError("nombre entier attendu")
                    if (lo is not None and value < lo) or (hi is not None and value > hi):
                        raise ValueError(f"doit être entre {lo} et {hi}")
            except (TypeError, ValueError) as exc:
                errors[key] = str(exc) if str(exc) else "valeur invalide"
                continue
            values[key] = value
        if errors:
            raise HTTPException(422, {"errors": errors})
        for key, value in values.items():
            setattr(cfg, key, value)
        save_config(config_path, cfg)
        return {"config": cfg.to_dict()}

    return r
