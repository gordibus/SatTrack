"""Recherche des satellites GPS recus : capture de quelques secondes sur 1575,42 MHz puis correlation.

C'est le test de reception satellite le plus simple : une trentaine de satellites GPS
emettent en permanence, dont une dizaine au-dessus de l'horizon. Chacun a son code ; un
pic de correlation l'identifie, et son Doppler doit coller a celui prevu par son orbite.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from satrx.gnss.acquire import L1_HZ, acquire_deep
from satrx.gnss.sky import TLE_URL, SkySatellite, parse_gps_tle, sky

SAMPLE_RATE_HZ = 4_000_000
TLE_TTL_S = 12 * 3600.0
MIN_ELEVATION_DEG = 5.0
WIDE_SPAN_HZ = 4_000.0     # tant que l'erreur de frequence du HackRF n'est pas mesuree
PRIOR_SPAN_HZ = 1_500.0    # autour de la mesure precedente : le quartz derive de plusieurs centaines de Hz par minute
NARROW_SPAN_HZ = 500.0     # ensuite
# Pic exige, en ecarts-types du bruit de correlation. Le bruit seul atteint 5,5 a 6,5 sur le million de
# cases explorees : en dessous de 8 (recherche large) ou 6,5 (recherche fine) ce n'est pas une detection.
THRESHOLD_WIDE, THRESHOLD_NARROW = 8.0, 6.5
OFFSET_TOLERANCE_HZ = 120.0  # tous les satellites partagent la meme erreur de recepteur
PRIOR_MAX_AGE_S = 1800.0     # au-dela, l'erreur du recepteur a pu deriver : on la remesure
HISTORY_MAX = 2000


class GnssService:
    def __init__(self, data_dir: Path, config: Callable[[], dict[str, Any]], hackrf_busy: Callable[[], Optional[str]],
                 release_hackrf: Callable[[], None]) -> None:
        self._tle_path = data_dir / "gps_tle.txt"
        self._config = config
        self._hackrf_busy = hackrf_busy
        self._release = release_hackrf
        self._history_path = data_dir / "gnss_history.json"
        self._lock = threading.Lock()
        self._stop_watch = threading.Event()
        self._prior: Optional[tuple[float, float]] = None  # (heure, erreur du recepteur en Hz) de la derniere mesure
        self._last_received: set[int] = set()
        self.state: dict[str, Any] = {"running": False, "step": "", "done": 0, "total": 0, "error": None,
                                      "result": None, "watch": None}

    # --- orbites ---------------------------------------------------------
    def _tles(self) -> dict[int, tuple[str, str, str]]:
        fresh = self._tle_path.exists() and time.time() - self._tle_path.stat().st_mtime < TLE_TTL_S
        if not fresh:
            try:
                with urllib.request.urlopen(TLE_URL, timeout=10) as resp:
                    text = resp.read().decode("ascii", "replace")
                if parse_gps_tle(text):
                    self._tle_path.parent.mkdir(parents=True, exist_ok=True)
                    self._tle_path.write_text(text, encoding="ascii")
            except OSError:
                pass  # hors ligne : on garde l'ancien fichier s'il existe
        try:
            return parse_gps_tle(self._tle_path.read_text(encoding="ascii"))
        except OSError:
            raise HTTPException(502, "orbites GPS indisponibles (CelesTrak injoignable)")

    def sky(self, when: Optional[datetime] = None) -> list[SkySatellite]:
        cfg = self._config()
        return sky(self._tles(), cfg["latitude_deg"], cfg["longitude_deg"], cfg.get("elevation_m", 0.0), when)

    # --- recherche -------------------------------------------------------
    def start(self, seconds: float, watch_minutes: float = 0.0, every_s: float = 120.0) -> None:
        """Une recherche, ou un suivi : une recherche toutes les `every_s` secondes pendant `watch_minutes`."""
        with self._lock:
            if self.state["running"]:
                raise HTTPException(409, "recherche déjà en cours")
            self._release()  # arrete le radar avions et l'ecoute radio
            busy = self._hackrf_busy()
            if busy:
                raise HTTPException(409, busy)
            self._tles()  # echoue tout de suite si les orbites manquent
            self._stop_watch.clear()
            watch = {"until": time.time() + watch_minutes * 60, "every_s": every_s, "scans": 0} if watch_minutes else None
            self.state = {"running": True, "step": "Capture du signal…", "done": 0, "total": 0, "error": None,
                          "result": self.state.get("result"), "watch": watch}
        threading.Thread(target=self._run, args=(seconds,), daemon=True).start()

    def stop_watch(self) -> None:
        self._stop_watch.set()

    def _run(self, seconds: float) -> None:
        watch = self.state["watch"]
        try:
            while True:
                started = time.time()
                self.state["step"] = "Capture du signal…"
                result = self._scan(seconds)
                self.state["result"] = result
                self._remember(result)
                if watch is None:
                    break
                watch["scans"] += 1
                next_at = started + watch["every_s"]
                if next_at >= watch["until"]:
                    break
                watch["next_at"] = next_at
                self.state["step"] = "En attente de la prochaine mesure"
                if self._stop_watch.wait(max(0.0, next_at - time.time())):
                    break
                # Le HackRF est libre entre deux mesures : on s'arrete si autre chose l'a pris.
                busy = self._hackrf_busy()
                if busy:
                    raise HTTPException(409, f"suivi arrêté : {busy}")
        except HTTPException as exc:
            self.state["error"] = str(exc.detail)
        except Exception as exc:  # une erreur ne doit pas laisser l'etat bloque sur "en cours"
            self.state["error"] = f"{type(exc).__name__} : {exc}"
        finally:
            self.state["running"] = False
            self.state["step"] = ""
            self.state["watch"] = None

    # --- historique ------------------------------------------------------
    def history(self) -> list[dict[str, Any]]:
        try:
            return json.loads(self._history_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _remember(self, result: dict[str, Any]) -> None:
        keep = ("prn", "elevation_deg", "azimuth_deg", "received", "cn0_db_hz", "doppler_measured_hz",
                "doppler_predicted_hz")
        entry = {"at": result["at"], "measured_ppm": result["measured_ppm"],
                 "satellites": [{k: sat[k] for k in keep} for sat in result["satellites"]]}
        items = (self.history() + [entry])[-HISTORY_MAX:]
        tmp = self._history_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._history_path)

    def clear_history(self) -> None:
        self._history_path.unlink(missing_ok=True)

    def _capture(self, seconds: float) -> tuple[np.ndarray, datetime, float]:
        fd, name = tempfile.mkstemp(suffix=".cs8")
        os.close(fd)
        path = Path(name)
        when = datetime.now(timezone.utc)
        try:
            try:
                subprocess.run(
                    ["hackrf_transfer", "-r", str(path), "-f", str(int(L1_HZ)), "-s", str(SAMPLE_RATE_HZ),
                     "-a", "1", "-l", "40", "-g", "40", "-n", str(int(SAMPLE_RATE_HZ * (seconds + 0.5)))],
                    capture_output=True, timeout=seconds + 20,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as exc:
                raise HTTPException(500, f"hackrf_transfer introuvable : {exc}")
            except subprocess.TimeoutExpired:
                raise HTTPException(500, "le HackRF ne répond pas")
            raw = np.fromfile(path, dtype=np.int8).astype(np.float32)
        finally:
            path.unlink(missing_ok=True)
        if len(raw) < SAMPLE_RATE_HZ * 2:
            raise HTTPException(500, "la capture est vide (HackRF débranché ?)")
        saturation = float((np.abs(raw) > 126).mean())
        skip = int(SAMPLE_RATE_HZ * 0.4)  # regime transitoire du HackRF
        return (raw[0::2] + 1j * raw[1::2])[skip:].astype(np.complex64), when, saturation

    def _scan(self, seconds: float) -> dict[str, Any]:
        iq, when, saturation = self._capture(seconds)
        all_sats = self.sky(when)
        visible = sorted((s for s in all_sats if s.elevation_deg >= MIN_ELEVATION_DEG), key=lambda s: -s.elevation_deg)
        self.state.update(total=len(visible), done=0)
        # Erreur de frequence du HackRF : on part de la derniere mesure si elle est recente (recherche
        # plus etroite, donc plus rapide), sinon de la correction PPM de la configuration. Dans les deux
        # cas elle est remesuree sur le premier satellite net, car le quartz derive avec la temperature.
        prior = self._prior if self._prior and time.time() - self._prior[0] < PRIOR_MAX_AGE_S else None
        offset = prior[1] if prior else -float(self._config().get("ppm_correction", 0)) * 1e-6 * L1_HZ
        first_span = PRIOR_SPAN_HZ if prior else WIDE_SPAN_HZ
        # Les satellites recus la derniere fois d'abord : ce sont eux qui donneront le plus vite la reference.
        visible.sort(key=lambda sat: (sat.prn not in self._last_received, -sat.elevation_deg))
        locked = False
        rows: list[dict[str, Any]] = []
        pending: list[tuple[SkySatellite, Any]] = []
        hits: dict[int, tuple[SkySatellite, Any]] = {}  # satellites recus : (prevision, mesure)
        for i, s in enumerate(visible):
            self.state.update(step=f"PRN {s.prn} ({s.elevation_deg:.0f}° de hauteur)", done=i)
            span, threshold = (NARROW_SPAN_HZ, THRESHOLD_NARROW) if locked else (first_span, THRESHOLD_WIDE)
            hit, _ = acquire_deep(iq, SAMPLE_RATE_HZ, s.prn, s.doppler_hz + offset, span)
            found = hit.snr >= threshold
            if found and not locked:
                offset = hit.doppler_hz - s.doppler_hz  # premiere mesure de l'erreur du recepteur
                locked = True
                # Les satellites deja testes sans succes meritent un second essai, plus fin.
                for earlier, _ in pending:
                    again, _ = acquire_deep(iq, SAMPLE_RATE_HZ, earlier.prn, earlier.doppler_hz + offset, NARROW_SPAN_HZ)
                    ok = (again.snr >= THRESHOLD_NARROW
                          and abs((again.doppler_hz - earlier.doppler_hz) - offset) <= OFFSET_TOLERANCE_HZ)
                    rows.append(self._row(earlier, again, ok, offset))
                    if ok:
                        hits[earlier.prn] = (earlier, again)
                pending = []
            elif found and abs((hit.doppler_hz - s.doppler_hz) - offset) > OFFSET_TOLERANCE_HZ:
                found = False  # frequence incoherente avec les autres satellites : fausse alerte
            if locked:
                rows.append(self._row(s, hit, found, offset))
                if found:
                    hits[s.prn] = (s, hit)
            else:
                pending.append((s, hit))
        rows += [self._row(s, hit, False, None) for s, hit in pending]
        self.state["done"] = len(visible)
        received = [r for r in rows if r["received"]]
        if hits:
            # Erreur du recepteur : mediane sur les satellites recus, pour que le Doppler de chacun
            # soit mesure par rapport aux autres et non par rapport a lui-meme.
            offset = float(np.median([h.doppler_hz - sat.doppler_hz for sat, h in hits.values()]))
            locked = True
            self._prior = (time.time(), offset)
            for r in received:
                r["doppler_measured_hz"] = round(hits[r["prn"]][1].doppler_hz - offset)
            self._last_received = set(hits)
        else:
            locked = False
            self._prior = None  # rien recu : la prochaine mesure repart en recherche large
        return {
            "at": when.isoformat(timespec="seconds"), "seconds": seconds, "saturation_pct": round(saturation * 100, 2),
            "visible": len(visible), "received": len(received),
            "receiver_offset_hz": round(offset) if locked else None,
            "measured_ppm": round(-offset / L1_HZ * 1e6, 1) if locked else None,
            "satellites": sorted(rows, key=lambda r: -r["elevation_deg"]),
            "below_horizon": len(all_sats) - len(visible),
        }

    @staticmethod
    def _row(s: SkySatellite, hit: Any, received: bool, offset: Optional[float]) -> dict[str, Any]:
        return {"prn": s.prn, "name": s.name, "elevation_deg": round(s.elevation_deg, 1),
                "azimuth_deg": round(s.azimuth_deg, 1), "doppler_predicted_hz": round(s.doppler_hz),
                "received": received, "peak_sigma": hit.snr,
                "cn0_db_hz": hit.cn0_db_hz if received else None,
                "doppler_measured_hz": round(hit.doppler_hz - offset) if received and offset is not None else None}


class ScanBody(BaseModel):
    seconds: float = 4.0
    watch_minutes: float = 0.0   # 0 : une seule recherche
    every_s: float = 120.0


def make_router(service: GnssService, run: Callable[..., Any]) -> APIRouter:
    r = APIRouter(prefix="/api/gnss")

    @r.get("")
    def state() -> dict[str, Any]:
        return service.state

    @r.get("/sky")
    async def current_sky() -> dict[str, Any]:
        sats = await run(service.sky)
        return {"satellites": [{"prn": s.prn, "name": s.name, "elevation_deg": round(s.elevation_deg, 1),
                                "azimuth_deg": round(s.azimuth_deg, 1)} for s in sats
                               if s.elevation_deg >= MIN_ELEVATION_DEG]}

    @r.post("/scan")
    async def scan(body: ScanBody) -> dict[str, Any]:
        await run(service.start, max(2.0, min(10.0, body.seconds)), max(0.0, min(360.0, body.watch_minutes)),
                  max(30.0, min(1800.0, body.every_s)))
        return service.state

    @r.post("/watch/stop")
    def watch_stop() -> dict[str, Any]:
        service.stop_watch()
        return service.state

    @r.get("/history")
    def history() -> dict[str, Any]:
        return {"scans": service.history()}

    @r.delete("/history")
    def clear_history() -> dict[str, Any]:
        service.clear_history()
        return {"scans": []}

    return r
