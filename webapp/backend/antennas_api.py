"""Antennes : liste, antenne branchee, et ce qu'elle peut recevoir (data/antennas.json).

Le TUI n'a pas cette notion : ce fichier est propre a la webapp et ne touche pas a config.json.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from satrx.antenna.bandtest import analyse, sweep
from satrx.antenna.profiles import AntennaStore, suitability

TEST_SECONDS = 10.0


class ConnectBody(BaseModel):
    id: Optional[str] = None  # None : aucune antenne declaree


class AntennaBody(BaseModel):
    name: str
    lo_mhz: float
    hi_mhz: float
    directional: bool = False
    gain_dbi: float = 0.0
    note: str = ""


def snapshot(store: AntennaStore) -> dict[str, Any]:
    connected = store.connected()
    return {"connected": connected.to_dict() if connected else None,
            "antennas": [a.to_dict() for a in store.list()]}


def annotate(store: AntennaStore, passes: list[dict[str, Any]]) -> None:
    """Ajoute a chaque passage si l'antenne branchee couvre sa frequence."""
    antenna = store.connected()
    for p in passes:
        freq = p.get("freq_mhz")
        s = suitability(antenna, freq * 1e6 if freq else None)
        p["antenna_ok"] = s.ok
        p["antenna_note"] = s.reason


def make_router(store: AntennaStore, hackrf_busy: Callable[[], Optional[str]] = lambda: None,
                release_hackrf: Callable[[], None] = lambda: None) -> APIRouter:
    r = APIRouter(prefix="/api/antennas")
    testing = threading.Lock()
    last: dict[str, Any] = {}  # dernier test : {"antenna", "at", "bands"}

    @r.post("/test")
    def test() -> dict[str, Any]:
        """Mesure ce que l'antenne branchee recoit des emetteurs permanents (FM, TNT, 4G, WiFi)."""
        if not testing.acquire(blocking=False):
            raise HTTPException(409, "test déjà en cours")
        try:
            release_hackrf()  # arrete le radar avions et l'ecoute radio
            busy = hackrf_busy()
            if busy:
                raise HTTPException(409, busy)
            try:
                freqs, power = sweep(TEST_SECONDS)
            except OSError as exc:
                raise HTTPException(500, f"hackrf_sweep introuvable : {exc}")
            bands = analyse(freqs, power)
            if not bands:
                raise HTTPException(500, "le balayage n'a rien renvoyé (HackRF débranché ?)")
            antenna = store.connected()
            for b in bands:  # la bande declaree annonce-t-elle une reception que la mesure ne voit pas ?
                declared = antenna is not None and antenna.lo_hz <= b["hi_mhz"] * 1e6 and antenna.hi_hz >= b["lo_mhz"] * 1e6
                b["declared"] = declared
            last.clear()
            last.update({"antenna": antenna.to_dict() if antenna else None, "at": time.time(), "bands": bands})
            return last
        finally:
            testing.release()

    @r.get("/test")
    def last_test() -> dict[str, Any]:
        return last

    @r.get("")
    def get() -> dict[str, Any]:
        return snapshot(store)

    @r.put("/connected")
    def connect(body: ConnectBody) -> dict[str, Any]:
        try:
            store.connect(body.id)
        except KeyError:
            raise HTTPException(404, "antenne inconnue")
        return snapshot(store)

    @r.post("")
    def add(body: AntennaBody) -> dict[str, Any]:
        try:
            store.add(body.name, body.lo_mhz, body.hi_mhz, body.directional, body.gain_dbi, body.note)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return snapshot(store)

    @r.delete("/{antenna_id}")
    def remove(antenna_id: str) -> dict[str, Any]:
        try:
            store.remove(antenna_id)
        except KeyError:
            raise HTTPException(404, "antenne inconnue")
        return snapshot(store)

    return r
