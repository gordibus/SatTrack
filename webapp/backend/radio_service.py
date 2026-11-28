"""Ecoute radio (AM aviation, FM etroite, radio FM) avec le HackRF, son pousse en direct au navigateur.

L'audio part par WebSocket (/ws/radio) en PCM 16 bits mono a 16 kHz ; des messages JSON
d'etat (niveau, silencieux) s'intercalent environ 4 fois par seconde. Le son peut etre
enregistre a la demande en WAV dans data/recordings.
"""
from __future__ import annotations

import asyncio
import csv
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from satrx.radio.airband import distance_km, suggest
from satrx.radio.bands import BANDS, Band, band, custom_band, find_active
from satrx.radio.frequencies import MODES, ROLES, FreqSet, FrequencyStore, parse_frequency
from satrx.radio.am import AUDIO_RATE_HZ
from satrx.radio.receiver import RadioReceiver

STATUS_EVERY_S = 0.25
_QUEUE_MAX = 64  # ~2 s d'audio : au-dela, le client est trop lent et on jette


class RdsNames:
    """Noms RDS deja reconnus, par frequence : le scanner les affiche sans avoir a se caler dessus."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        try:
            self.names: dict[str, dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.names = {}

    def remember(self, freq_hz: int, info: dict[str, Any]) -> None:
        entry = {"ps": info["ps"], "pi": info["pi"], "pty": info["pty"]}
        key = str(freq_hz)
        with self._lock:
            if all(self.names.get(key, {}).get(k) == v for k, v in entry.items()):
                return
            self.names[key] = {**entry, "seen": time.strftime("%Y-%m-%d")}
            tmp = self._path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.names, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self._path)

    def near(self, freq_hz: int, tolerance_hz: int = 50_000) -> Optional[dict[str, Any]]:
        best = min(self.names, key=lambda k: abs(int(k) - freq_hz), default=None)
        return self.names[best] if best is not None and abs(int(best) - freq_hz) <= tolerance_hz else None


class Recordings:
    """Pistes audio enregistrees (WAV mono 16 bits a 16 kHz), une par ecoute."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._lock = threading.Lock()
        self._wav: Optional[wave.Wave_write] = None
        self.current: Optional[dict[str, Any]] = None  # {"name", "frames"}

    def start(self, freq_hz: int, label: str) -> None:
        with self._lock:
            self._close_locked()
            self.folder.mkdir(parents=True, exist_ok=True)
            mhz = f"{freq_hz / 1e6:.3f}".replace(".", ",")
            tag = re.sub(r"[^\w\-]+", "_", label, flags=re.ASCII).strip("_")[:32]
            name = f"{time.strftime('%Y-%m-%d_%H-%M-%S')}_{mhz}MHz{'_' + tag if tag and 'MHz' not in label else ''}.wav"
            wav = wave.open(str(self.folder / name), "wb")
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(AUDIO_RATE_HZ)
            self._wav = wav
            self.current = {"name": name, "frames": 0}

    def write(self, pcm: bytes) -> None:
        with self._lock:
            if self._wav is not None and self.current is not None:
                self._wav.writeframes(pcm)
                self.current["frames"] += len(pcm) // 2

    def stop(self) -> Optional[str]:
        with self._lock:
            name = self.current["name"] if self.current else None
            self._close_locked()
            return name

    def _close_locked(self) -> None:
        if self._wav is not None:
            self._wav.close()
        self._wav = None
        self.current = None

    def status(self) -> Optional[dict[str, Any]]:
        c = self.current
        return {"name": c["name"], "seconds": round(c["frames"] / AUDIO_RATE_HZ, 1)} if c else None

    def list(self) -> list[dict[str, Any]]:
        if not self.folder.is_dir():
            return []
        out = []
        active = self.current["name"] if self.current else None
        for f in sorted(self.folder.glob("*.wav"), reverse=True):
            if f.name == active:
                continue
            st = f.stat()
            out.append({"name": f.name, "bytes": st.st_size,
                        "seconds": round(max(0, st.st_size - 44) / 2 / AUDIO_RATE_HZ, 1),
                        "created": st.st_mtime})
        return out

    def path(self, name: str) -> Path:
        f = (self.folder / name).resolve()
        if f.parent != self.folder.resolve() or f.suffix != ".wav" or not f.is_file():
            raise HTTPException(404, "enregistrement introuvable")
        return f


class RadioService:
    def __init__(self, hackrf_busy: Callable[[], Optional[str]], before_start: Callable[[], None],
                 store: FrequencyStore, rds_names: RdsNames, recordings: Recordings) -> None:
        self.store = store
        self.recordings = recordings
        self.rds_names = rds_names
        self._hackrf_busy = hackrf_busy
        self._before_start = before_start
        self._lock = threading.Lock()
        self.receiver: Optional[RadioReceiver] = None
        self.params: dict[str, Any] = {}
        self.scanning = False
        self._subs: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[Any]]] = set()
        self._last_status = 0.0
        self.last_open_at: Optional[float] = None
        self.dropped = 0  # paquets audio jetes : un navigateur ne suivait pas
        self.collecting: Optional[dict[str, Any]] = None  # recherche des noms RDS en cours
        self._cancel_collect = threading.Event()

    @property
    def running(self) -> bool:
        return self.receiver is not None and self.receiver.running

    # --- reception -------------------------------------------------------
    def start(self, freq_hz: int, lna_db: int, vga_db: int, amp: bool, squelch_db: float, label: str,
              denoise: bool = True, mode: str = "am") -> None:
        with self._lock:
            self._stop_locked()
            self._before_start()
            busy = self._hackrf_busy()
            if busy:
                raise HTTPException(409, busy)
            self.params = {"freq_hz": freq_hz, "lna_db": lna_db, "vga_db": vga_db, "amp": amp,
                           "squelch_db": squelch_db, "label": label, "denoise": denoise, "mode": mode}
            self.receiver = RadioReceiver(freq_hz, self._on_audio, lna_db=lna_db, vga_db=vga_db, amp=amp,
                                       squelch_db=squelch_db, denoise=denoise, mode=mode)
            self.last_open_at = None
            try:
                self.receiver.start()
            except OSError as exc:
                self.receiver = None
                raise HTTPException(500, f"hackrf_transfer introuvable : {exc}")

    def _stop_locked(self) -> None:
        self.recordings.stop()  # une piste par ecoute : changer de frequence la termine
        if self.receiver is not None:
            self.receiver.stop()

    def start_recording(self) -> None:
        if not self.running or self.collecting is not None:
            raise HTTPException(409, "aucune écoute en cours")
        self.recordings.start(self.params["freq_hz"], self.params.get("label", ""))

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def set_squelch(self, squelch_db: float) -> None:
        if self.receiver is not None:
            self.receiver.squelch.threshold_db = squelch_db
        self.params["squelch_db"] = squelch_db

    def set_denoise(self, on: bool) -> None:
        if self.receiver is not None:
            self.receiver.denoise = on
        self.params["denoise"] = on

    def snapshot(self) -> dict[str, Any]:
        r = self.receiver
        return {
            "running": self.running, "scanning": self.scanning, "params": self.params,
            "error": r.error if r else None, "started_at": r.started_at if r and self.running else None,
            "snr_db": round(r.snr_db, 1) if r and self.running else None,
            "open": bool(r and self.running and r.squelch.open),
            "last_open_at": self.last_open_at, "audio_rate_hz": AUDIO_RATE_HZ,
            "samples_out": r.samples_out if r else 0, "dropped": self.dropped,
            "rds": self._rds(r) if r and r.rds and self.running else None,
            "collecting": self.collecting,
            "recording": self.recordings.status(),
        }

    # --- diffusion aux navigateurs ----------------------------------------
    # --- recherche des noms RDS ---------------------------------------------
    def collect_names(self, freqs_hz: list[int], seconds_each: float) -> None:
        """Ecoute chaque station quelques secondes, sans son, pour noter son nom RDS.

        Le scan ne voit que la puissance : le nom ne s'obtient qu'en se calant sur la station.
        S'arrete des que le nom est recu ; l'ecoute en cours reprend a la fin.
        """
        with self._lock:
            if self.collecting is not None or self.scanning:
                raise HTTPException(409, "une recherche ou un scan est déjà en cours")
            resume = dict(self.params) if self.running else None
            self.collecting = {"done": 0, "total": len(freqs_hz), "freq_hz": None, "found": 0}
            self._cancel_collect.clear()

        def run() -> None:
            try:
                for i, f in enumerate(freqs_hz):
                    if self._cancel_collect.is_set():
                        break
                    self.collecting = {**(self.collecting or {}), "done": i, "freq_hz": f}
                    try:
                        self.start(f, 32, 30, False, 0.0, "Recherche du nom…", False, "wfm")
                    except HTTPException:
                        break  # HackRF pris ailleurs
                    end = time.monotonic() + seconds_each
                    while time.monotonic() < end and not self._cancel_collect.is_set():
                        r = self.receiver
                        if r is not None and r.rds is not None and r.rds.ps:
                            self.rds_names.remember(f, r.rds.snapshot())
                            self.collecting["found"] += 1  # type: ignore[index]
                            break
                        time.sleep(0.2)
                self.stop()
            finally:
                self.collecting = None
                if resume:
                    try:
                        self.start(**resume)
                    except HTTPException:
                        pass

        threading.Thread(target=run, daemon=True).start()

    def cancel_collect(self) -> None:
        self._cancel_collect.set()

    def _rds(self, r: RadioReceiver) -> dict[str, Any]:
        snap = dict(r.rds.snapshot())  # type: ignore[union-attr]
        known = self.rds_names.near(r.freq_hz)
        snap["known_ps"] = known["ps"] if known else None  # nom memorise, affiche en attendant le RDS
        return snap

    def subscribe(self, loop: asyncio.AbstractEventLoop) -> asyncio.Queue[Any]:
        q: asyncio.Queue[Any] = asyncio.Queue(maxsize=_QUEUE_MAX)
        self._subs.add((loop, q))
        return q

    def unsubscribe(self, q: asyncio.Queue[Any]) -> None:
        self._subs = {s for s in self._subs if s[1] is not q}

    def _put(self, q: asyncio.Queue[Any], item: Any) -> None:
        if q.full():
            self.dropped += 1
        else:
            q.put_nowait(item)

    def _publish(self, item: Any) -> None:
        for loop, q in list(self._subs):
            try:
                loop.call_soon_threadsafe(self._put, q, item)
            except RuntimeError:  # boucle fermee
                self._subs.discard((loop, q))

    def _on_audio(self, pcm: bytes, snr_db: float, is_open: bool) -> None:
        if is_open:
            self.last_open_at = time.time()
        if self.collecting is None:  # la recherche des noms se fait en silence
            self._publish(pcm)
            self.recordings.write(pcm)
        now = time.monotonic()
        if now - self._last_status >= STATUS_EVERY_S:
            self._last_status = now
            snap = self.snapshot()
            rds = snap.get("rds")
            if rds and rds.get("ps") and rds.get("synced") and self.receiver is not None:
                self.rds_names.remember(self.receiver.freq_hz, rds)
            self._publish(snap)

    # --- scanner ------------------------------------------------------------
    def scan(self, b: Band, seconds: float) -> dict[str, Any]:
        """Balaye la bande pendant `seconds` et liste les frequences actives.

        Une emission vocale est intermittente : on garde le maximum de chaque point sur
        toute la duree, compare au bruit de fond de la bande. L'ecoute en cours reprend apres.
        """
        with self._lock:
            if self.scanning:
                raise HTTPException(409, "scan déjà en cours")
            resume = dict(self.params) if self.running else None
            self._stop_locked()
            self._before_start()
            busy = self._hackrf_busy()
            if busy:
                raise HTTPException(409, busy)
            self.scanning = True
        try:
            freqs, peak = _sweep(b, seconds)
        finally:
            self.scanning = False
        sets = self.store.list()
        floor, active = find_active(freqs, peak, b, skip_hz=(120_000_000,))  # raie interne du HackRF
        known = {e.freq_hz: (st.name, e) for st in sets for e in st.entries}
        for a in active:
            hit = next(((name, e) for f, (name, e) in known.items() if abs(f - a["freq_hz"]) <= b.grid_hz / 2), None)
            a["known"] = {"set": hit[0], "label": hit[1].label, "channel": hit[1].channel, "mode": hit[1].mode} if hit else None
            a["rds"] = self.rds_names.near(a["freq_hz"]) if b.mode == "wfm" else None
        # Niveau de chaque frequence des jeux comprise dans la bande (barres d'activite des listes).
        levels = {}
        for f_hz in sorted(known):
            if b.lo_hz <= f_hz <= b.hi_hz:
                near = np.abs(freqs - f_hz) <= max(4_000, b.bin_hz)
                if near.any():
                    levels[str(f_hz)] = round(float(peak[near].max()) - floor, 1)
        if resume:
            self.start(**resume)
        return {"band": _band_dict(b), "seconds": seconds, "floor_db": round(floor, 1), "active": active,
                "levels": levels, "resumed": bool(resume)}


def _band_dict(b: Band) -> dict[str, Any]:
    return {"key": b.key, "label": b.label, "lo_hz": b.lo_hz, "hi_hz": b.hi_hz, "mode": b.mode,
            "grid_hz": b.grid_hz, "note": b.note}


def _sweep(b: Band, seconds: float) -> tuple[np.ndarray, np.ndarray]:
    fd, path = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    lo_mhz = b.lo_hz // 1_000_000
    hi_mhz = max(lo_mhz + 1, -(-b.hi_hz // 1_000_000))
    try:
        proc = subprocess.Popen(
            ["hackrf_sweep", "-f", f"{lo_mhz}:{hi_mhz}", "-w", str(b.bin_hz),
             "-l", str(b.lna_db), "-g", str(b.vga_db), "-r", path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        time.sleep(seconds)
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        peaks: dict[float, float] = {}
        with open(path, newline="") as fh:
            for row in csv.reader(fh):
                try:
                    lo, width = int(row[2]), float(row[4])
                    values = [float(v) for v in row[6:]]
                except (IndexError, ValueError):
                    continue  # derniere ligne coupee par l'arret
                for k, v in enumerate(values):
                    f = lo + (k + 0.5) * width
                    if v > peaks.get(f, -999.0):
                        peaks[f] = v
    except OSError as exc:
        raise HTTPException(500, f"hackrf_sweep introuvable : {exc}")
    finally:
        Path(path).unlink(missing_ok=True)
    if not peaks:
        raise HTTPException(500, "le balayage n'a rien renvoyé (HackRF débranché ?)")
    f = np.array(sorted(peaks))
    return f, np.array([peaks[k] for k in f])


# --- API -------------------------------------------------------------------
class StartBody(BaseModel):
    freq_hz: Optional[int] = None
    channel: Optional[str] = None  # nom de canal aviation, converti en frequence reelle
    label: str = ""
    lna_db: int = 32
    vga_db: int = 30
    amp: bool = False
    squelch_db: float = 6.0
    denoise: bool = True
    mode: str = "am"


class SquelchBody(BaseModel):
    squelch_db: float


class DenoiseBody(BaseModel):
    on: bool


class NewSetBody(BaseModel):
    name: str
    source: str = ""
    airport_lat: Optional[float] = None
    airport_lon: Optional[float] = None


class EntryBody(BaseModel):
    channel: str  # frequence en MHz, telle que sur les cartes ("119,255")
    role: str = "autre"
    label: str = ""
    mode: str = "am"


class SuggestBody(BaseModel):
    altitude_ft: Optional[float] = None
    vertical_rate_fpm: Optional[float] = None
    speed_kt: Optional[float] = None
    lat: Optional[float] = None
    lon: Optional[float] = None


class CollectBody(BaseModel):
    freqs_hz: list[int]
    seconds_each: float = 6.0


class ScanBody(BaseModel):
    band: str = "aviation"         # cle d'une bande, ou "custom" avec lo_mhz / hi_mhz / mode
    lo_mhz: Optional[float] = None
    hi_mhz: Optional[float] = None
    mode: str = "nfm"
    seconds: float = 8.0


def _nearest_airport(sets: list[FreqSet], lat: Optional[float], lon: Optional[float]) -> Optional[FreqSet]:
    """Jeu dont l'aeroport est le plus proche de l'avion (a moins de 150 km), sinon le premier qui en a un."""
    with_airport = [st for st in sets if st.airport_lat is not None and st.airport_lon is not None]
    if not with_airport:
        return None
    if lat is None or lon is None:
        return with_airport[0]
    best = min(with_airport, key=lambda st: distance_km(lat, lon, st.airport_lat, st.airport_lon))  # type: ignore[arg-type]
    return best if distance_km(lat, lon, best.airport_lat, best.airport_lon) < 150 else None  # type: ignore[arg-type]


def _store_call(fn: Callable[[], Any]) -> Any:
    """Traduit les erreurs du stockage des jeux en reponses HTTP lisibles."""
    try:
        return fn()
    except KeyError:
        raise HTTPException(404, "jeu ou fréquence introuvable")
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def make_router(service: RadioService) -> APIRouter:
    r = APIRouter(prefix="/api/radio")

    @r.get("")
    def state() -> dict[str, Any]:
        return service.snapshot()

    @r.get("/sets")
    def sets() -> dict[str, Any]:
        return {"roles": ROLES, "modes": MODES, "sets": [st.to_dict() for st in service.store.list()]}

    @r.get("/bands")
    def bands() -> dict[str, Any]:
        return {"bands": [_band_dict(b) for b in BANDS], "modes": MODES}

    @r.post("/sets")
    def create_set(body: NewSetBody) -> dict[str, Any]:
        return _store_call(lambda: service.store.create(body.name, body.source, body.airport_lat,
                                                        body.airport_lon).to_dict())

    @r.post("/sets/import")
    def import_set(body: dict[str, Any]) -> dict[str, Any]:
        return _store_call(lambda: service.store.import_set(body).to_dict())

    @r.post("/sets/{set_id}/duplicate")
    def duplicate_set(set_id: str) -> dict[str, Any]:
        return _store_call(lambda: service.store.duplicate(set_id).to_dict())

    @r.get("/sets/{set_id}/export")
    def export_set(set_id: str) -> JSONResponse:
        st = _store_call(lambda: service.store.get(set_id))
        data = st.to_dict(with_freq=False)
        data.pop("builtin", None)
        return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="{st.id}.json"'})

    @r.delete("/sets/{set_id}")
    def delete_set(set_id: str) -> dict[str, Any]:
        _store_call(lambda: service.store.delete(set_id))
        return {"deleted": set_id}

    @r.post("/sets/{set_id}/entries")
    def add_entry(set_id: str, body: EntryBody) -> dict[str, Any]:
        label = body.label.strip()
        if not label and body.mode == "wfm":  # station FM sans nom : celui recu en RDS, s'il est connu
            try:
                known = service.rds_names.near(parse_frequency(body.channel))
            except ValueError:
                known = None
            label = known["ps"] if known else ""
        return _store_call(lambda: service.store.add_entry(set_id, body.channel, body.role, label,
                                                           body.mode).to_dict())

    @r.delete("/sets/{set_id}/entries/{entry_id}")
    def delete_entry(set_id: str, entry_id: str) -> dict[str, Any]:
        _store_call(lambda: service.store.delete_entry(set_id, entry_id))
        return {"deleted": entry_id}

    @r.post("/start")
    def start(body: StartBody) -> dict[str, Any]:
        if body.channel:
            try:
                freq = parse_frequency(body.channel)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
        elif body.freq_hz:
            freq = body.freq_hz
        else:
            raise HTTPException(422, "fréquence manquante")
        if body.mode not in MODES:
            raise HTTPException(422, f"mode inconnu : {body.mode}")
        if not 1_000_000 <= freq <= 6_000_000_000:
            raise HTTPException(422, "frequence hors de la plage du HackRF (1 MHz - 6 GHz)")
        lna = max(0, min(40, body.lna_db // 8 * 8))
        vga = max(0, min(62, body.vga_db // 2 * 2))
        service.start(freq, lna, vga, body.amp, max(0.0, min(30.0, body.squelch_db)),
                      body.label or (f"Canal {body.channel}" if body.channel else ""), body.denoise, body.mode)
        return service.snapshot()

    @r.post("/stop")
    def stop() -> dict[str, Any]:
        service.stop()
        return service.snapshot()

    @r.post("/squelch")
    def squelch(body: SquelchBody) -> dict[str, Any]:
        service.set_squelch(max(0.0, min(30.0, body.squelch_db)))
        return service.snapshot()

    @r.get("/rds-names")
    def rds_names() -> dict[str, Any]:
        return service.rds_names.names

    @r.post("/rds-names/collect")
    def collect(body: CollectBody) -> dict[str, Any]:
        freqs = [f for f in body.freqs_hz if 87_500_000 <= f <= 108_000_000][:60]
        if not freqs:
            raise HTTPException(422, "aucune station FM à interroger")
        service.collect_names(freqs, max(2.0, min(15.0, body.seconds_each)))
        return service.snapshot()

    @r.post("/rds-names/cancel")
    def cancel_collect() -> dict[str, Any]:
        service.cancel_collect()
        return service.snapshot()

    @r.post("/record/start")
    def record_start() -> dict[str, Any]:
        service.start_recording()
        return service.snapshot()

    @r.post("/record/stop")
    def record_stop() -> dict[str, Any]:
        service.recordings.stop()
        return service.snapshot()

    @r.get("/recordings")
    def recordings() -> dict[str, Any]:
        return {"recordings": service.recordings.list()}

    @r.get("/recordings/{name}")
    def recording_file(name: str, download: bool = False) -> FileResponse:
        f = service.recordings.path(name)
        return FileResponse(f, media_type="audio/wav", filename=f.name if download else None)

    @r.delete("/recordings/{name}")
    def recording_delete(name: str) -> dict[str, Any]:
        service.recordings.path(name).unlink()
        return {"deleted": name}

    @r.post("/denoise")
    def denoise(body: DenoiseBody) -> dict[str, Any]:
        service.set_denoise(body.on)
        return service.snapshot()

    @r.post("/suggest")
    def suggestion(body: SuggestBody) -> dict[str, Any]:
        st = _nearest_airport(service.store.list(), body.lat, body.lon)
        if st is None:
            return {"phase": "Inconnue", "reason": "aucun jeu de fréquences avec un aéroport proche de cet avion",
                    "roles": [], "set": None, "channels": []}
        s = suggest(body.altitude_ft, body.vertical_rate_fpm, body.speed_kt, body.lat, body.lon,
                    st.airport_lat, st.airport_lon, st.name)  # type: ignore[arg-type]
        channels = [e.to_dict() for role in s.roles for e in st.entries if e.role == role]
        return {"phase": s.phase, "reason": s.reason, "roles": list(s.roles),
                "set": {"id": st.id, "name": st.name}, "channels": channels}

    @r.post("/scan")
    def scan(body: ScanBody) -> dict[str, Any]:
        try:
            if body.band == "custom":
                if body.lo_mhz is None or body.hi_mhz is None:
                    raise ValueError("indique le début et la fin de la plage")
                b = custom_band(round(body.lo_mhz * 1e6), round(body.hi_mhz * 1e6), body.mode)
            else:
                b = band(body.band)
        except KeyError:
            raise HTTPException(404, f"bande inconnue : {body.band}")
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return service.scan(b, max(2.0, min(30.0, body.seconds)))

    return r
