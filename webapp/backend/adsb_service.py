"""Suivi d'avions (ADS-B 1090 MHz) avec le HackRF, pilote depuis la web app."""
from __future__ import annotations

import threading
import time
from dataclasses import asdict
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from satrx.adsb.receiver import AdsbReceiver
from satrx.adsb.tracker import AircraftTracker


class AdsbService:
    def __init__(self, config: Callable[[], dict[str, Any]], hackrf_busy: Callable[[], Optional[str]],
                 before_start: Callable[[], None] = lambda: None) -> None:
        self._config = config
        self._hackrf_busy = hackrf_busy
        self._before_start = before_start  # libere le HackRF (ecoute radio en cours)
        self._lock = threading.Lock()
        self.receiver: Optional[AdsbReceiver] = None
        self.tracker: Optional[AircraftTracker] = None
        self.settings = {"lna_db": 40, "vga_db": 40, "amp": False}
        self._rate: list[tuple[float, int]] = []

    @property
    def running(self) -> bool:
        return self.receiver is not None and self.receiver.running

    def start(self, lna_db: int, vga_db: int, amp: bool) -> None:
        with self._lock:
            if self.running:
                return
            self._before_start()
            busy = self._hackrf_busy()
            if busy:
                raise HTTPException(409, busy)
            cfg = self._config()
            self.tracker = AircraftTracker(cfg.get("latitude_deg", 0.0), cfg.get("longitude_deg", 0.0),
                                           cfg.get("elevation_m", 0.0))
            self.settings = {"lna_db": lna_db, "vga_db": vga_db, "amp": amp}
            tracker_lock = threading.Lock()
            tracker = self.tracker

            def on_message(msg):  # type: ignore[no-untyped-def]
                with tracker_lock:
                    tracker.update(msg)

            self._tracker_lock = tracker_lock
            self.receiver = AdsbReceiver(on_message, lna_db=lna_db, vga_db=vga_db, amp=amp)
            self._rate = []
            try:
                self.receiver.start()
            except OSError as exc:
                self.receiver = None
                raise HTTPException(500, f"hackrf_transfer introuvable : {exc}")

    def stop(self) -> None:
        with self._lock:
            if self.receiver is not None:
                self.receiver.stop()

    def snapshot(self) -> dict[str, Any]:
        r, t = self.receiver, self.tracker
        out: dict[str, Any] = {"running": self.running, "settings": self.settings, "error": r.error if r else None,
                               "started_at": r.started_at if r and self.running else None,
                               "signal_level": round(r.signal_level, 1) if r else 0.0,
                               "frames_seen": r.frames_seen if r else 0, "frames_valid": r.frames_valid if r else 0,
                               "messages_per_s": 0.0, "aircraft": []}
        if r is None or t is None:
            return out
        now = time.time()
        self._rate.append((now, r.frames_valid))
        self._rate = [p for p in self._rate if now - p[0] <= 10.0]
        if len(self._rate) > 1 and self._rate[-1][0] > self._rate[0][0]:
            out["messages_per_s"] = round((self._rate[-1][1] - self._rate[0][1]) / (self._rate[-1][0] - self._rate[0][0]), 1)
        with self._tracker_lock:
            t.prune(now)
            aircraft = []
            for a in t.aircraft.values():
                d = asdict(a)
                d["seen_s_ago"] = round(now - a.last_seen, 1)
                d["position_s_ago"] = round(now - a.position_time, 1) if a.position_time else None
                for k in ("azimuth_deg", "elevation_deg", "range_km", "speed_kt", "track_deg", "lat", "lon"):
                    if d[k] is not None:
                        d[k] = round(d[k], 4 if k in ("lat", "lon") else 1)
                aircraft.append(d)
        aircraft.sort(key=lambda a: (a["range_km"] is None, a["range_km"] or 0))
        out["aircraft"] = aircraft
        return out


class StartBody(BaseModel):
    lna_db: int = 40
    vga_db: int = 40
    amp: bool = False


def make_router(service: AdsbService) -> APIRouter:
    r = APIRouter(prefix="/api/adsb")

    @r.get("")
    def state() -> dict[str, Any]:
        return service.snapshot()

    @r.post("/start")
    def start(body: StartBody) -> dict[str, Any]:
        lna = max(0, min(40, body.lna_db // 8 * 8))
        vga = max(0, min(62, body.vga_db // 2 * 2))
        service.start(lna, vga, body.amp)
        return {"running": True}

    @r.post("/stop")
    def stop() -> dict[str, Any]:
        service.stop()
        return {"running": False}

    return r
