"""Pilotage manuel de la monture EXOS-II depuis la web app.

S'appuie sur satrx.antenna.exos2_backend.ExosIIBackend sans le modifier : une
sous-classe locale publie chaque rapport de position (affichage en direct) et
permet d'interrompre un deplacement (bouton STOP).

Un seul acces au port serie a la fois : le verrou est partage avec la sonde
d'etat du dashboard, qui saute ses lectures pendant un deplacement.
"""
from __future__ import annotations

import datetime
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from satrx.antenna.exos2_backend import ExosIIBackend, build_stop_frame, radec_to_azel

MIN_EL_DEG = 1.0   # la raquette ignore les cibles qu'elle croit sous l'horizon
MAX_EL_DEG = 88.0


class Cancelled(Exception):
    """Deplacement interrompu par STOP."""


@dataclass
class LivePosition:
    azimuth_deg: float
    elevation_deg: float
    ra_hours: float
    dec_deg: float
    at: float


class _WebMount(ExosIIBackend):
    """ExosIIBackend qui remonte chaque rapport et s'arrete sur demande."""

    def __init__(self, controller: "MountController", *args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        super().__init__(*args, **kwargs)
        self._controller = controller

    def _read_position_report(self, timeout_s: float = 3.0):  # type: ignore[no-untyped-def]
        if self._controller.cancel.is_set():
            raise Cancelled()
        report = super()._read_position_report(timeout_s)
        if report is not None:
            self._controller.publish(self, report)
        if self._controller.cancel.is_set():
            raise Cancelled()
        return report


class MountController:
    def __init__(self, config: Callable[[], dict]) -> None:
        self._config = config
        self.lock = threading.Lock()   # acces exclusif au port serie
        self.cancel = threading.Event()
        self.action: Optional[str] = None
        self.last_result: str = ""
        self.last_result_at: float = 0.0
        self.live: Optional[LivePosition] = None

    # --- etat -----------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self.action is not None

    def publish(self, backend: ExosIIBackend, report: tuple[float, float]) -> None:
        cfg = self._config()
        utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        ra = backend.from_mount_ra(report[0], utc)
        az, el = radec_to_azel(ra, report[1], cfg.get("latitude_deg", 0.0), cfg.get("longitude_deg", 0.0), utc)
        self.live = LivePosition(round(az % 360.0, 2), round(el, 2), report[0], report[1], time.time())

    def _finish(self, result: str) -> None:
        self.last_result, self.last_result_at = result, time.time()
        self.action = None

    # --- commandes ------------------------------------------------------
    def start(self, label: str, job: Callable[[ExosIIBackend], str], wait_s: float = 0.0) -> bool:
        """Lance un deplacement en tache de fond ; False si un autre est en cours ou le port pris.

        wait_s : delai accorde a une lecture d'etat du dashboard pour liberer le port.
        """
        if self.busy:
            return False
        got = self.lock.acquire(timeout=wait_s) if wait_s > 0 else self.lock.acquire(blocking=False)
        if not got:
            return False
        self.cancel.clear()
        self.action = label
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return True

    def _run(self, job: Callable[[ExosIIBackend], str]) -> None:
        cfg = self._config()
        backend = _WebMount(self, cfg.get("rotator_port") or "", cfg.get("latitude_deg", 0.0),
                            cfg.get("longitude_deg", 0.0))
        result = "ERROR:inconnu"
        try:
            backend.connect()
            result = job(backend)
        except Cancelled:
            result = "STOP"
        except Exception as exc:  # port occupe, monture eteinte...
            result = f"ERROR:{exc}"
        finally:
            try:
                if backend._serial is not None:
                    backend._send(build_stop_frame())
                    backend.disconnect()
            except Exception:
                pass
            self._finish(result)
            self.lock.release()

    def goto(self, az: float, el: float) -> bool:
        az, el = az % 360.0, max(MIN_EL_DEG, min(MAX_EL_DEG, el))
        return self.start(f"Vers AZ {az:.1f}° / EL {el:.1f}°",
                          lambda b: b.park_at(az, el, timeout_s=300.0, tolerance_deg=0.3), wait_s=6.0)

    def jog(self, d_az: float, d_el: float) -> bool:
        if self.live is None:
            return False
        return self.goto(self.live.azimuth_deg + d_az, self.live.elevation_deg + d_el)

    def home(self) -> bool:
        return self.start("Retour au zéro (N, horizontale)", lambda b: b.park_home(timeout_s=300.0), wait_s=6.0)

    def stop(self) -> str:
        """STOP : interrompt le deplacement en cours, sinon envoie STOP directement."""
        if self.busy:
            self.cancel.set()
            return "arret demande"
        ok = self.start("STOP", lambda b: "STOP", wait_s=10.0)  # _run envoie STOP dans tous les cas
        return "STOP envoye" if ok else "port occupe"
