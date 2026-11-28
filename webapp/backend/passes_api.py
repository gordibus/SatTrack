"""Onglet Passages : memes calculs que satrx/tui/tabs/passes.py, servis en JSON.

Lit et ecrit les memes fichiers que le TUI (data/favorites.json,
data/scheduled_tasks.json) avec les memes fonctions de satrx.tui.models.
"""
from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from satrx.acquisition.categories import (
    CATEGORIES,
    GEO_SATELLITES,
    category_of,
    decoder_for,
    load_overrides,
    save_overrides,
)
from satrx.acquisition.satellite_catalog import hackrf_center_with_ppm, lookup_by_name, lookup_by_norad
from satrx.tracking.orbit import orbit_class, pointing_at
from satrx.tracking.passes import compute_trajectory, find_passes
from satrx.tracking.station import GroundStation
from satrx.tracking.tle import fetch_tle_celestrak
from satrx.tui.models import (
    KNOWN_SATELLITES,
    FavoriteEntry,
    ScheduledTask,
    load_config,
    load_favorites,
    load_scheduled_tasks,
    save_favorites,
    save_scheduled_tasks,
)

MIN_ELEVATION_DEG = 10.0
TLE_TTL_S = 6 * 3600.0
PASSES_TTL_S = 10 * 60.0
# Satellites dont on peut reellement decoder les images avec ce materiel (LRPT 137 MHz).
# NOAA 15/18/19 sont arretes, METEOR-M2 2 est hors service.
DECODABLE = {57166, 59051}


class PassesService:
    def __init__(self, data_dir: Path) -> None:
        self._data = data_dir
        self._lock = threading.Lock()
        self._tle: dict[int, tuple[float, Any]] = {}
        self._cache: Optional[tuple[float, list[dict[str, Any]]]] = None
        self._extra: dict[int, list[dict[str, Any]]] = {}  # resultats de recherche

    # --- fichiers partages avec le TUI ---------------------------------
    @property
    def config(self):  # type: ignore[no-untyped-def]
        return load_config(self._data / "config.json")

    def favorites(self) -> list[FavoriteEntry]:
        return load_favorites(self._data / "favorites.json")

    def categories(self) -> dict[int, str]:
        return load_overrides(self._data / "categories.json")

    def _station(self) -> GroundStation:
        c = self.config
        return GroundStation(name=c.station_name, latitude_deg=c.latitude_deg,
                             longitude_deg=c.longitude_deg, elevation_m=c.elevation_m)

    def satellite(self, norad_id: int):  # type: ignore[no-untyped-def]
        cached = self._tle.get(norad_id)
        if cached and time.time() - cached[0] < TLE_TTL_S:
            return cached[1]
        sat = fetch_tle_celestrak(norad_id, timeout_s=8.0)
        self._tle[norad_id] = (time.time(), sat)
        return sat

    # --- calculs ---------------------------------------------------------
    def _passes_for(self, norad_id: int, name: str, hours: float, limit: int) -> list[dict[str, Any]]:
        from skyfield.api import load as sf_load

        ts = sf_load.timescale()
        now = datetime.now(timezone.utc)
        sat = self.satellite(norad_id)
        station = self._station()
        found = find_passes(sat, station, ts.from_datetime(now), ts.from_datetime(now + timedelta(hours=hours)),
                            min_elevation_deg=MIN_ELEVATION_DEG)
        profile = lookup_by_norad(norad_id) or lookup_by_name(name)
        modulation = profile.modulation if profile else None
        out = []
        for p in found[:limit]:
            aos, los = p.rise_time.utc_datetime(), p.set_time.utc_datetime()
            traj = compute_trajectory(sat, station, p.rise_time, (los - aos).total_seconds(), n_samples=3)
            out.append({
                "id": f"{norad_id}-{int(aos.timestamp())}",
                "satellite_name": name,
                "norad_id": norad_id,
                "aos_utc": aos.isoformat(),
                "los_utc": los.isoformat(),
                "culmination_utc": p.culminate_time.utc_datetime().isoformat(),
                "duration_s": round((los - aos).total_seconds()),
                "max_elevation_deg": round(p.max_elevation_deg, 1),
                "aos_azimuth_deg": round(traj[0].azimuth_deg, 1),
                "los_azimuth_deg": round(traj[-1].azimuth_deg, 1),
                "freq_mhz": round(profile.tx_freq_hz / 1e6, 3) if profile else None,
                "modulation": modulation,
                "decodable": norad_id in DECODABLE,
            })
        return out

    def list_passes(self, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            if not refresh and self._cache and time.time() - self._cache[0] < PASSES_TTL_S:
                passes = self._cache[1]
            else:
                if refresh:
                    self._tle.clear()
                entries = list(self.favorites())
                ids = {f.norad_id for f in entries}
                entries += [k for k in KNOWN_SATELLITES if k.norad_id not in ids]
                geo_ids = {g.norad_id for g in GEO_SATELLITES}
                entries = [e for e in entries if e.norad_id not in geo_ids]

                def one(e: FavoriteEntry) -> list[dict[str, Any]]:
                    try:
                        if orbit_class(self.satellite(e.norad_id)) == "geostationnaire":
                            return []
                        return self._passes_for(e.norad_id, e.name, hours=24, limit=3)
                    except Exception:  # TLE injoignable : on continue avec les autres
                        return []

                # Telechargements TLE en parallele : ~1 s au lieu de ~6 s.
                with ThreadPoolExecutor(max_workers=8) as pool:
                    passes = [p for chunk in pool.map(one, entries) for p in chunk]
                self._cache = (time.time(), passes)
            fav_ids = {f.norad_id for f in self.favorites()}
            merged = {p["id"]: p for p in passes}
            for extra in self._extra.values():
                merged.update({p["id"]: p for p in extra})
            now = datetime.now(timezone.utc).isoformat()
            cats = self.categories()
            items = [self._with_category(dict(p, is_favorite=p["norad_id"] in fav_ids), cats)
                     for p in merged.values() if p["los_utc"] > now]
            items.sort(key=lambda p: p["aos_utc"])
            return {"computed_at": datetime.fromtimestamp(self._cache[0], timezone.utc).isoformat(timespec="seconds"),
                    "passes": items}

    @staticmethod
    def _with_category(item: dict[str, Any], cats: dict[int, str]) -> dict[str, Any]:
        cat = category_of(item["norad_id"], cats)
        item["category"] = cat
        item["category_label"] = CATEGORIES[cat].label
        item["decoder"] = decoder_for(cat, item.get("modulation"))
        return item

    def search(self, query: str) -> dict[str, Any]:
        q = query.strip()
        norad_id: Optional[int] = None
        name = q
        try:
            norad_id = int(q)
        except ValueError:
            for k in KNOWN_SATELLITES:
                if q.upper() in k.name.upper():
                    norad_id, name = k.norad_id, k.name
                    break
        if norad_id is None:
            raise HTTPException(404, f"'{q}' introuvable : essayer avec le NORAD ID (ex. 57166)")
        sat = self.satellite(norad_id)
        name = sat.name or name
        if orbit_class(sat) == "geostationnaire":
            raise HTTPException(422, f"{name} est géostationnaire : pas de passages, voir l'onglet Géostationnaires")
        found = self._passes_for(norad_id, name, hours=48, limit=5)
        self._extra[norad_id] = found
        return {"satellite_name": name, "norad_id": norad_id, "count": len(found)}

    def track(self, norad_id: int, aos_iso: str, los_iso: str) -> list[dict[str, float]]:
        from skyfield.api import load as sf_load

        aos, los = datetime.fromisoformat(aos_iso), datetime.fromisoformat(los_iso)
        ts = sf_load.timescale()
        pts = compute_trajectory(self.satellite(norad_id), self._station(), ts.from_datetime(aos),
                                 (los - aos).total_seconds(), n_samples=60)
        return [{"t": round(p.seconds_from_start), "az": round(p.azimuth_deg, 2), "el": round(p.elevation_deg, 2)}
                for p in pts]

    def toggle_favorite(self, norad_id: int, name: str) -> bool:
        favs = self.favorites()
        if any(f.norad_id == norad_id for f in favs):
            favs = [f for f in favs if f.norad_id != norad_id]
            now_fav = False
        else:
            favs.append(FavoriteEntry(norad_id, name))
            now_fav = True
        save_favorites(self._data / "favorites.json", favs)
        return now_fav

    def schedule(self, norad_id: int, name: str, aos_iso: str, los_iso: str) -> dict[str, Any]:
        """Meme tache que PlannedTab.add_task_from_pass (TUI)."""
        cfg = self.config
        aos, los = datetime.fromisoformat(aos_iso), datetime.fromisoformat(los_iso)
        path = self._data / "scheduled_tasks.json"
        tasks = load_scheduled_tasks(path)
        for t in tasks:
            if t.norad_id == norad_id and t.status == "attente" and abs((t.start_utc - aos).total_seconds()) < 60:
                raise HTTPException(409, "ce passage est deja planifie")
        profile = lookup_by_norad(norad_id) or lookup_by_name(name)
        freq_hz = hackrf_center_with_ppm(profile, cfg.ppm_correction) if profile else 137_700_000.0
        task = ScheduledTask(
            task_id=str(uuid.uuid4())[:8], satellite_name=name, norad_id=norad_id, start_utc=aos,
            duration_s=(los - aos).total_seconds(), center_freq_hz=freq_hz,
            sample_rate_hz=cfg.default_sample_rate_msps * 1e6, lna_gain_db=cfg.default_lna_gain_db,
            vga_gain_db=cfg.default_vga_gain_db, amplifier=cfg.default_amplifier,
        )
        tasks.append(task)
        save_scheduled_tasks(path, tasks)
        return task.to_dict()

    # --- geostationnaires -------------------------------------------------
    def geo(self) -> list[dict[str, Any]]:
        from skyfield.api import load as sf_load

        ts = sf_load.timescale()
        t = ts.from_datetime(datetime.now(timezone.utc))
        cats = self.categories()
        out = []
        for g in GEO_SATELLITES:
            item: dict[str, Any] = {"norad_id": g.norad_id, "satellite_name": g.name, "downlink": g.downlink}
            try:
                az, el = pointing_at(self.satellite(g.norad_id), self._station(), t)
                item.update(azimuth_deg=round(float(az), 2), elevation_deg=round(float(el), 2), visible=bool(el > 0.0), error=None)
            except Exception as exc:
                item.update(azimuth_deg=None, elevation_deg=None, visible=False, error=str(exc))
            out.append(self._with_category(item, cats))
        return out

    # --- categories -------------------------------------------------------
    def category_table(self) -> dict[str, Any]:
        cats = self.categories()
        seen: dict[int, dict[str, Any]] = {}
        for e in [*self.favorites(), *KNOWN_SATELLITES]:
            seen.setdefault(e.norad_id, {"norad_id": e.norad_id, "satellite_name": e.name, "orbit": "defilant"})
        for g in GEO_SATELLITES:
            seen[g.norad_id] = {"norad_id": g.norad_id, "satellite_name": g.name, "orbit": "geostationnaire"}
        rows = [self._with_category(dict(r, modulation=(lookup_by_norad(r["norad_id"]).modulation
                                                        if lookup_by_norad(r["norad_id"]) else None)), cats)
                for r in seen.values()]
        rows.sort(key=lambda r: (r["orbit"], r["satellite_name"]))
        return {"categories": [{"key": c.key, "label": c.label, "decoders": c.decoders} for c in CATEGORIES.values()],
                "satellites": rows}

    def set_category(self, norad_id: int, category: str) -> dict[str, Any]:
        if category not in CATEGORIES:
            raise HTTPException(422, f"catégorie inconnue : {category}")
        cats = self.categories()
        cats[norad_id] = category
        save_overrides(self._data / "categories.json", cats)
        return {"norad_id": norad_id, "category": category}

    def scheduled_keys(self) -> set[str]:
        tasks = load_scheduled_tasks(self._data / "scheduled_tasks.json")
        return {f"{t.norad_id}-{int(t.start_utc.timestamp())}" for t in tasks if t.status == "attente"}


class PassRef(BaseModel):
    norad_id: int
    satellite_name: str
    aos_utc: str
    los_utc: str


class CategoryBody(BaseModel):
    norad_id: int
    category: str


def make_router(service: PassesService, run: Callable[..., Any],
                annotate: Optional[Callable[[list[dict[str, Any]]], None]] = None) -> APIRouter:
    """run : execute une fonction bloquante hors de la boucle (reseau, calculs).

    annotate : complete chaque passage (ex. l'antenne branchee couvre-t-elle sa frequence).
    """
    r = APIRouter(prefix="/api")
    # Calcul anticipe au demarrage : la page Passages s'affiche ensuite immediatement.
    threading.Thread(target=lambda: _quiet(service.list_passes), daemon=True).start()

    @r.get("/passes")
    async def passes(refresh: bool = False) -> dict[str, Any]:
        data = await run(service.list_passes, refresh)
        keys = await run(service.scheduled_keys)
        for p in data["passes"]:
            p["scheduled"] = p["id"] in keys
        if annotate:
            annotate(data["passes"])
        return data

    @r.get("/passes/search")
    async def search(q: str) -> dict[str, Any]:
        try:
            return await run(service.search, q)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(502, f"TLE introuvable pour '{q}' : {exc}")

    @r.get("/passes/track")
    async def track(norad_id: int, aos_utc: str, los_utc: str) -> list[dict[str, float]]:
        return await run(service.track, norad_id, aos_utc, los_utc)

    @r.get("/geo")
    async def geo() -> list[dict[str, Any]]:
        return await run(service.geo)

    @r.get("/categories")
    async def categories() -> dict[str, Any]:
        return await run(service.category_table)

    @r.put("/categories")
    async def set_category(body: CategoryBody) -> dict[str, Any]:
        return await run(service.set_category, body.norad_id, body.category)

    @r.post("/favorites/toggle")
    async def favorite(body: PassRef) -> dict[str, Any]:
        return {"is_favorite": await run(service.toggle_favorite, body.norad_id, body.satellite_name)}

    @r.post("/planned")
    async def plan(body: PassRef) -> dict[str, Any]:
        return await run(service.schedule, body.norad_id, body.satellite_name, body.aos_utc, body.los_utc)

    return r


def _quiet(fn: Callable[[], Any]) -> None:
    try:
        fn()
    except Exception:
        pass
