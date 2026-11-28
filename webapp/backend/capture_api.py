"""Onglets Planifie et En cours : file des captures, declenchement, enregistrement et suivi.

Reprend satrx/tui/tabs/planned.py et active.py avec les memes fonctions satrx et
les memes fichiers (data/scheduled_tasks.json, data/raw/*.cs8 + sidecar .json),
en corrigeant ce que le TUI ne fait pas : l'annulation arrete vraiment
hackrf_transfer, le sidecar contient la frequence du satellite et le decalage,
et "decoder a la fin" lance reellement le decodage LRPT.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from satrx.antenna.profiles import suitability
from satrx.acquisition.params import RecordingParams, SdrDevice
from satrx.acquisition.recorder import parse_hackrf_stats_line, start_recording_process, write_metadata_sidecar
from satrx.acquisition.satellite_catalog import lookup_by_name, lookup_by_norad
from satrx.antenna.exos2_backend import ExosIIBackend, avoid_lower_meridian_crossing
from satrx.tracking.passes import compute_trajectory, interpolate_azel
from satrx.tracking.station import GroundStation
from satrx.tui.models import ScheduledTask, load_scheduled_tasks, save_scheduled_tasks

GOTO_INTERVAL_S = 5.0
TRACK_MIN_EL_DEG = 5.0
PREPOSITION_S = 120.0      # la monture se place au point de lever 2 min avant
SCHEDULER_TICK_S = 2.0


class TaskStore:
    """Acces serialise a data/scheduled_tasks.json (meme format que le TUI)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()

    def load(self) -> list[ScheduledTask]:
        return load_scheduled_tasks(self.path)

    def update(self, task_id: str, **fields: Any) -> Optional[ScheduledTask]:
        with self.lock:
            tasks = self.load()
            found = None
            for t in tasks:
                if t.task_id == task_id:
                    for k, v in fields.items():
                        setattr(t, k, v)
                    found = t
            if found is not None:
                save_scheduled_tasks(self.path, tasks)
            return found


class CaptureRun:
    """Une capture en cours : hackrf_transfer + suivi de la monture."""

    def __init__(self, task: ScheduledTask) -> None:
        self.task = task
        self.started_at = time.time()
        self.stop_requested = threading.Event()
        self.done = threading.Event()
        self.log: deque[str] = deque(maxlen=300)
        self.power_dbfs: Optional[float] = None
        self.mib: float = 0.0
        self.output_file: Optional[str] = None
        self.result: str = "en cours"
        self.trajectory: list[Any] = []
        self.pointing: list[Any] = []
        self.satellite: Any = None
        self.tx_freq_hz: Optional[float] = None
        self.rotator_target: Optional[tuple[float, float]] = None
        self.rotator_msg: str = ""
        self.auto_decode = True

    def say(self, line: str) -> None:
        self.log.append(f"{datetime.now():%H:%M:%S}  {line}")


class CaptureService:
    def __init__(self, root: Path, config: Callable[[], dict[str, Any]], store: TaskStore, controller: Any,
                 satellite_for: Callable[[int], Any], on_before_capture: Callable[[], None],
                 decode: Callable[[Path], Any], antenna: Optional[Callable[[], Any]] = None) -> None:
        self.root = root
        self._antenna = antenna or (lambda: None)  # antenne branchee (satrx.antenna.profiles.Antenna) ou None
        self._config = config
        self.store = store
        self.controller = controller
        self._satellite_for = satellite_for
        self._before = on_before_capture
        self._decode = decode
        self.run: Optional[CaptureRun] = None
        self.last_run: Optional[CaptureRun] = None
        self.scheduler_enabled = True
        self._prepositioned: set[str] = set()
        self._lock = threading.Lock()
        threading.Thread(target=self._scheduler, daemon=True).start()

    # ------------------------------------------------------------------ scheduler
    def _scheduler(self) -> None:
        while True:
            time.sleep(SCHEDULER_TICK_S)
            try:
                self._tick()
            except Exception:  # le planificateur ne doit jamais s'arreter
                pass

    def _tick(self) -> None:
        if not self.scheduler_enabled or self.busy:
            return
        now = datetime.now(timezone.utc)
        for t in sorted(self.store.load(), key=lambda t: t.start_utc):
            if t.status != "attente":
                continue
            end = t.start_utc + timedelta(seconds=t.duration_s)
            if end <= now:
                self.store.update(t.task_id, status="annule")  # passage manque (app arretee)
                continue
            lead = (t.start_utc - now).total_seconds()
            if 0 < lead <= PREPOSITION_S and t.task_id not in self._prepositioned:
                self._prepositioned.add(t.task_id)
                self._preposition(t)
            if lead <= 0:
                self.start(t.task_id)
            return  # une seule tache a la fois, la plus proche

    def _mount_needed(self) -> bool:
        """Une antenne omnidirectionnelle recoit tout le ciel : inutile de bouger la monture."""
        antenna = self._antenna()
        return antenna is None or antenna.directional

    def _preposition(self, t: ScheduledTask) -> None:
        if not (self._config().get("rotator_port") or "") or not self._mount_needed():
            return
        try:
            traj = self._trajectory(t, n=30)
            first = next((p for p in traj if p.elevation_deg >= TRACK_MIN_EL_DEG), None)
            if first is not None:
                self.controller.goto(first.azimuth_deg, max(first.elevation_deg, 5.0))
        except Exception:
            pass

    # ------------------------------------------------------------------ etat
    @property
    def busy(self) -> bool:
        return self.run is not None and not self.run.done.is_set()

    def _station(self) -> GroundStation:
        c = self._config()
        return GroundStation(name=c.get("station_name", "station"), latitude_deg=c["latitude_deg"],
                             longitude_deg=c["longitude_deg"], elevation_m=c.get("elevation_m", 0.0))

    def _trajectory(self, t: ScheduledTask, n: int = 120) -> list[Any]:
        from skyfield.api import load as sf_load

        ts = sf_load.timescale()
        sat = self._satellite_for(t.norad_id)
        return compute_trajectory(sat, self._station(), ts.from_datetime(t.start_utc), t.duration_s, n_samples=n)

    # ------------------------------------------------------------------ capture
    def start(self, task_id: str) -> CaptureRun:
        with self._lock:
            if self.busy:
                raise HTTPException(409, "une capture est déjà en cours")
            task = next((t for t in self.store.load() if t.task_id == task_id), None)
            if task is None:
                raise HTTPException(404, "tâche introuvable")
            if task.status not in ("attente",):
                raise HTTPException(409, f"tâche {task.status}")
            self._before()  # libere le HackRF (ADS-B) avant d'enregistrer
            run = CaptureRun(task)
            self.run = run
            self.store.update(task.task_id, status="en_cours")
            threading.Thread(target=self._capture, args=(run,), daemon=True).start()
            return run

    def _capture(self, run: CaptureRun) -> None:
        t = run.task
        cfg = self._config()
        profile = lookup_by_norad(t.norad_id) or lookup_by_name(t.satellite_name)
        run.tx_freq_hz = profile.tx_freq_hz if profile else None
        try:
            run.satellite = self._satellite_for(t.norad_id)
            run.trajectory = self._trajectory(t)
            run.pointing, crossing = avoid_lower_meridian_crossing(run.trajectory, cfg["latitude_deg"])
            if crossing is not None:
                run.say(f"⚠ Le passage franchit le nord sous le pôle à t+{crossing:.0f} s : suivi limité "
                        "à la plus longue partie, monture immobile sur l'autre.")
        except Exception as exc:
            run.say(f"⚠ Trajectoire indisponible ({exc}) : pas de suivi ni de Doppler.")

        antenna = self._antenna()
        if antenna is not None:
            check = suitability(antenna, run.tx_freq_hz)
            if not check.ok:
                run.say(f"⚠ {antenna.name} : {check.reason}. Le signal risque d'être absent.")
            if not antenna.directional:
                run.say(f"Antenne omnidirectionnelle ({antenna.name}) : monture laissée immobile.")
        if cfg.get("rotator_port") and run.pointing and self._mount_needed():
            if self.controller.busy:
                self.controller.stop()  # interrompt un pre-positionnement encore en route
            for _ in range(20):  # attend la fin d'un pre-positionnement eventuel
                if not self.controller.busy:
                    break
                time.sleep(0.5)
            if not self.controller.start(f"Suivi {t.satellite_name}", lambda b: self._track(run, b), wait_s=6.0):
                run.say("✖ Monture occupée : enregistrement sans suivi.")

        raw_dir = self.root / cfg.get("raw_dir", "data/raw")
        remaining = (t.start_utc + timedelta(seconds=t.duration_s) - datetime.now(timezone.utc)).total_seconds()
        duration = max(10.0, min(t.duration_s, remaining))
        params = RecordingParams(
            satellite_name=t.satellite_name, center_freq_hz=t.center_freq_hz, sample_rate_hz=t.sample_rate_hz,
            duration_s=duration, gain_db=t.vga_gain_db, lna_gain_db=t.lna_gain_db, amplifier_enabled=t.amplifier,
            satellite_freq_hz=profile.tx_freq_hz if profile else None,
            freq_offset_khz=(-profile.lo_offset_hz / 1000.0) if profile else None,
        )
        try:
            proc, metadata, path = start_recording_process(SdrDevice.HACKRF, params, raw_dir)
        except OSError as exc:
            run.say(f"✖ hackrf_transfer introuvable : {exc}")
            self._finish(run, "annule", "erreur : hackrf_transfer introuvable")
            return
        run.output_file = str(path)
        self.store.update(t.task_id, output_file=str(path))
        run.say(f"Enregistrement démarré → {path.name} ({duration:.0f} s)")
        assert proc.stdout is not None
        killed = False
        for line in proc.stdout:
            line = line.rstrip()
            stats = parse_hackrf_stats_line(line)
            if stats is not None:
                run.power_dbfs = stats.average_power_dbfs
                run.mib += stats.mib_transferred
            elif line:
                run.say(line)
            if run.stop_requested.is_set() and not killed:
                proc.terminate()
                killed = True
        proc.wait()
        write_metadata_sidecar(metadata, Path(str(path) + ".json"))
        if run.stop_requested.is_set():
            self._finish(run, "annule", "annulée")
            return
        if proc.returncode not in (0, None):
            run.say(f"⚠ hackrf_transfer a quitté avec le code {proc.returncode}")
        run.say(f"✓ Terminé. Fichier : {path.name}")
        self._finish(run, "termine", "terminée")
        if run.auto_decode and profile is not None and profile.modulation == "LRPT":
            try:
                self._decode(path)
                run.say("⚙ Décodage LRPT lancé (onglet Décodage).")
            except Exception as exc:
                run.say(f"⚠ Décodage non lancé : {exc}")

    def _finish(self, run: CaptureRun, status: str, result: str) -> None:
        run.result = result
        run.done.set()
        self.store.update(run.task.task_id, status=status)
        self.last_run = run

    def _track(self, run: CaptureRun, backend: ExosIIBackend) -> str:
        run.say(f"✓ Monture connectée, suivi toutes les {GOTO_INTERVAL_S:.0f} s")
        try:
            while not run.done.is_set() and not run.stop_requested.is_set():
                elapsed = (datetime.now(timezone.utc) - run.task.start_utc).total_seconds()
                az, el = interpolate_azel(run.pointing, max(0.0, elapsed))
                run.rotator_target = (az, el)
                if el >= TRACK_MIN_EL_DEG:
                    run.rotator_msg = backend.send_command(f"AZ{az:.1f} EL{el:.1f}")
                else:
                    run.rotator_msg = f"sous l'horizon ({el:.1f}°)"
                # attente decoupee pour reagir vite a la fin de capture ; lit aussi la position
                t_end = time.monotonic() + GOTO_INTERVAL_S
                while time.monotonic() < t_end and not run.done.is_set() and not run.stop_requested.is_set():
                    backend._read_position_report(1.5)
        finally:
            run.say("Parking vers le pôle (nord, hauteur = latitude)")
            res = backend.park_pole(timeout_s=240.0)
            run.say(f"Parking pôle → {res}")
        return "OK"

    def abort(self) -> None:
        if not self.busy:
            raise HTTPException(409, "aucune capture en cours")
        assert self.run is not None
        self.run.stop_requested.set()
        self.run.say("✗ Annulation demandée : arrêt de l'enregistrement")

    # ------------------------------------------------------------------ vues
    def live(self) -> dict[str, Any]:
        run = self.run if self.busy else None
        out: dict[str, Any] = {"active": run is not None, "scheduler_enabled": self.scheduler_enabled,
                               "last": None}
        last = self.last_run
        if last is not None and run is None:
            out["last"] = {"satellite_name": last.task.satellite_name, "result": last.result,
                           "output_file": Path(last.output_file).name if last.output_file else None,
                           "log": list(last.log)[-40:]}
        if run is None:
            return out
        t = run.task
        now = datetime.now(timezone.utc)
        elapsed = (now - t.start_utc).total_seconds()
        sat_az = sat_el = doppler = None
        if run.trajectory:
            sat_az, sat_el = interpolate_azel(run.trajectory, max(0.0, min(elapsed, t.duration_s)))
        if run.satellite is not None and run.tx_freq_hz:
            try:
                from skyfield.api import load as sf_load

                from satrx.tracking.doppler import doppler_shift_hz
                doppler = doppler_shift_hz(run.satellite, self._station(), sf_load.timescale().from_datetime(now),
                                           run.tx_freq_hz)
            except Exception:
                doppler = None
        out.update({
            "task": t.to_dict(),
            "elapsed_s": round(max(0.0, elapsed), 1),
            "remaining_s": round(max(0.0, t.duration_s - elapsed), 1),
            "power_dbfs": run.power_dbfs, "mib": round(run.mib, 1),
            "doppler_hz": round(doppler, 1) if doppler is not None else None,
            "sat_azimuth_deg": round(sat_az, 2) if sat_az is not None else None,
            "sat_elevation_deg": round(sat_el, 2) if sat_el is not None else None,
            "rotator_target": [round(v, 1) for v in run.rotator_target] if run.rotator_target else None,
            "rotator_msg": run.rotator_msg,
            "output_file": Path(run.output_file).name if run.output_file else None,
            "auto_decode": run.auto_decode,
            "log": list(run.log)[-80:],
            "trajectory": [{"t": round(p.seconds_from_start), "az": round(p.azimuth_deg, 2), "el": round(p.elevation_deg, 2)}
                           for p in run.trajectory[::2]],
        })
        return out

    def planned(self) -> list[dict[str, Any]]:
        out = []
        for t in sorted(self.store.load(), key=lambda t: t.start_utc, reverse=False):
            d = t.to_dict()
            d["seconds_until_start"] = round(t.seconds_until_start)
            d["output_name"] = Path(t.output_file).name if t.output_file else None
            out.append(d)
        return out


class CancelBody(BaseModel):
    task_id: str


class ToggleBody(BaseModel):
    enabled: bool


def make_router(service: CaptureService) -> APIRouter:
    r = APIRouter(prefix="/api")

    @r.get("/planned")
    def planned() -> dict[str, Any]:
        return {"tasks": service.planned(), "scheduler_enabled": service.scheduler_enabled,
                "capture_active": service.busy}

    @r.post("/planned/{task_id}/cancel")
    def cancel(task_id: str) -> dict[str, Any]:
        if service.busy and service.run is not None and service.run.task.task_id == task_id:
            service.abort()
            return {"status": "annule"}
        task = service.store.update(task_id, status="annule")
        if task is None:
            raise HTTPException(404, "tâche introuvable")
        return {"status": "annule"}

    @r.post("/planned/{task_id}/start")
    def start_now(task_id: str) -> dict[str, Any]:
        service.start(task_id)
        return {"started": True}

    @r.post("/planned/scheduler")
    def scheduler(body: ToggleBody) -> dict[str, Any]:
        service.scheduler_enabled = body.enabled
        return {"scheduler_enabled": service.scheduler_enabled}

    @r.get("/capture")
    def capture() -> dict[str, Any]:
        return service.live()

    @r.post("/capture/abort")
    def abort() -> dict[str, Any]:
        service.abort()
        return {"aborting": True}

    @r.post("/capture/auto-decode")
    def auto_decode(body: ToggleBody) -> dict[str, Any]:
        if service.run is not None:
            service.run.auto_decode = body.enabled
        return {"auto_decode": body.enabled}

    return r
