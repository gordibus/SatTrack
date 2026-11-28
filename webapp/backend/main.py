"""Backend FastAPI de la web app SatRX.

Reutilise le paquet satrx (src/) en lecture seule : aucun module existant n'est
modifie. Pour l'instant : etat du materiel (monture EXOS-II, HackRF, RTL-SDR),
servi en REST (/api/status) et pousse en direct par WebSocket (/ws/status).

Lancement (depuis la racine du projet) :
    .venv/Scripts/python -m uvicorn main:app --app-dir webapp/backend --port 8000
"""
from __future__ import annotations

import asyncio
import datetime
import json
import os
import struct
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from satrx.antenna.exos2_backend import (  # noqa: E402
    _CMD_POSITION_REPORT,
    _FRAME_HEADER,
    _FRAME_SIZE,
    build_get_site_location_frame,
    parse_position_frame,
    radec_to_azel,
)
from satrx.tui.hardware import detect_hardware  # noqa: E402

from adsb_service import AdsbService  # noqa: E402
from adsb_service import make_router as make_adsb_router  # noqa: E402
from capture_api import CaptureService, TaskStore  # noqa: E402
from capture_api import make_router as make_capture_router  # noqa: E402
from config_api import make_router as make_config_router  # noqa: E402
from gnss_api import GnssService, make_router as make_gnss_router  # noqa: E402
from antennas_api import annotate as annotate_antenna, make_router as make_antennas_router  # noqa: E402
from satrx.antenna.profiles import AntennaStore  # noqa: E402
from drivers import detect_usb  # noqa: E402
from files_api import FilesService  # noqa: E402
from files_api import make_router as make_files_router  # noqa: E402
from mount_control import LivePosition, MountController  # noqa: E402
from passes_api import PassesService, make_router  # noqa: E402
from radio_service import RadioService, RdsNames, Recordings  # noqa: E402
from satrx.radio.frequencies import FrequencyStore  # noqa: E402
from radio_service import make_router as make_radio_router  # noqa: E402

CONFIG_PATH = ROOT / "data" / "config.json"
_CMD_SITE_LOCATION_REPORT = 0xFE  # reponse a GET_SITE : (lon, lat) en float32
# Outils SDR Windows (hackrf_info, rtl_test) installes hors du PATH systeme.
SDR_BIN = Path(os.environ.get("LOCALAPPDATA", "")) / "sdr-tools" / "env" / "Library" / "bin"
if SDR_BIN.is_dir() and str(SDR_BIN) not in os.environ.get("PATH", ""):
    os.environ["PATH"] = f"{SDR_BIN}{os.pathsep}{os.environ.get('PATH', '')}"

MOUNT_POLL_S = 5.0
MOUNT_LIVE_S = 1.0  # rafraichissement pendant un deplacement commande depuis la web app
SDR_POLL_S = 15.0  # hackrf_info ouvre la cle USB : pas besoin de le lancer en boucle serree


def load_config() -> dict[str, Any]:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


@dataclass
class MountStatus:
    port: str = ""
    state: str = "inconnu"  # connecte | deconnecte | occupe | non configure
    detail: str = ""
    azimuth_deg: Optional[float] = None
    elevation_deg: Optional[float] = None
    ra_hours: Optional[float] = None
    dec_deg: Optional[float] = None
    site_lat_deg: Optional[float] = None
    site_lon_deg: Optional[float] = None
    checked_at: str = ""
    action: Optional[str] = None      # deplacement en cours (manette)
    last_result: str = ""
    last_result_at: str = ""


@dataclass
class SdrStatus:
    hackrf_connected: bool = False
    hackrf_firmware: str = ""
    rtlsdr_connected: bool = False
    rtlsdr_count: int = 0
    checked_at: str = ""
    hackrf_activity: str = ""  # ex. "réception ADS-B" quand la web app utilise le HackRF


@dataclass
class Status:
    station: dict[str, Any] = field(default_factory=dict)
    mount: MountStatus = field(default_factory=MountStatus)
    sdr: SdrStatus = field(default_factory=SdrStatus)
    usb: dict[str, Any] = field(default_factory=lambda: {"supported": True, "devices": [], "error": None, "checked_at": ""})
    server_time: str = ""


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def probe_mount(port: str, lat: float, lon: float, timeout_s: float = 4.0) -> MountStatus:
    """Interroge la monture sans la faire bouger : GET_SITE puis lecture d'un rapport 0xFF.

    Aucune trame de mouvement, de lieu ou d'heure n'est envoyee. Le port est ferme
    a la fin ; s'il est deja ouvert ailleurs (TUI en capture) l'etat est 'occupe'.
    """
    status = MountStatus(port=port, checked_at=_now_iso())
    if not port:
        status.state, status.detail = "non configure", "rotator_port absent de data/config.json"
        return status
    try:
        import serial
    except ImportError:
        status.state, status.detail = "deconnecte", "pyserial absent"
        return status
    try:
        ser = serial.Serial(port, baudrate=9600, bytesize=8, parity="N", stopbits=1,
                            timeout=0.5, rtscts=False, dsrdtr=False)
    except serial.SerialException as exc:
        text = str(exc)
        busy = "PermissionError" in text or "Access is denied" in text or "Accès refusé" in text
        status.state = "occupe" if busy else "deconnecte"
        status.detail = "port deja utilise (TUI ou capture en cours ?)" if busy else f"port {port} introuvable"
        return status
    try:
        ser.setRTS(True)
        ser.setDTR(True)
        ser.reset_input_buffer()
        ser.write(build_get_site_location_frame())
        buf, deadline = b"", time.monotonic() + timeout_s
        while time.monotonic() < deadline and status.ra_hours is None:
            buf += ser.read(_FRAME_SIZE)
            i = buf.find(_FRAME_HEADER)
            while i >= 0 and len(buf) - i >= _FRAME_SIZE:
                frame, buf = buf[i:i + _FRAME_SIZE], buf[i + _FRAME_SIZE:]
                if frame[4] == _CMD_SITE_LOCATION_REPORT:
                    status.site_lon_deg, status.site_lat_deg = struct.unpack("<ff", frame[5:13])
                elif frame[4] == _CMD_POSITION_REPORT:
                    status.ra_hours, status.dec_deg = parse_position_frame(frame)
                    break
                i = buf.find(_FRAME_HEADER)
    finally:
        ser.close()
    if status.ra_hours is None:
        status.state, status.detail = "deconnecte", f"aucune reponse sur {port} (monture eteinte ?)"
        return status
    utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    az, el = radec_to_azel(status.ra_hours, status.dec_deg, lat, lon, utc)
    status.azimuth_deg, status.elevation_deg = round(az % 360.0, 2), round(el, 2)
    status.state = "connecte"
    return status


def probe_sdr() -> SdrStatus:
    hw = detect_hardware(timeout=3.0, rotator_port="")
    return SdrStatus(hackrf_connected=hw.hackrf_detected, hackrf_firmware=hw.hackrf_fw,
                     rtlsdr_connected=hw.rtlsdr_detected, rtlsdr_count=hw.rtlsdr_count,
                     checked_at=_now_iso())


class StatusHub:
    """Sonde le materiel en tache de fond et diffuse l'etat aux clients WebSocket."""

    def __init__(self) -> None:
        self.status = Status()
        self.clients: set[WebSocket] = set()
        self._tasks: list[asyncio.Task[None]] = []

    def snapshot(self) -> dict[str, Any]:
        self.status.server_time = _now_iso()
        return asdict(self.status)

    async def _broadcast(self) -> None:
        data = self.snapshot()
        for ws in list(self.clients):
            try:
                await ws.send_json(data)
            except Exception:
                self.clients.discard(ws)

    def _probe_mount_locked(self, cfg: dict[str, Any]) -> Optional[MountStatus]:
        """Sonde la monture si personne n'utilise le port (sinon None)."""
        if not controller.lock.acquire(blocking=False):
            return None
        try:
            return probe_mount(cfg.get("rotator_port") or "", cfg.get("latitude_deg", 0.0), cfg.get("longitude_deg", 0.0))
        finally:
            controller.lock.release()

    async def _mount_loop(self) -> None:
        last_probe = 0.0
        while True:
            cfg = load_config()
            self.status.station = {k: cfg.get(k) for k in ("station_name", "latitude_deg", "longitude_deg", "elevation_m")}
            m = self.status.mount
            if controller.busy:
                live = controller.live
                m.state, m.detail = "en mouvement", ""
                if live is not None:
                    m.azimuth_deg, m.elevation_deg = live.azimuth_deg, live.elevation_deg
                    m.ra_hours, m.dec_deg = live.ra_hours, live.dec_deg
                    m.checked_at = datetime.datetime.fromtimestamp(live.at, datetime.timezone.utc).isoformat(timespec="seconds")
            elif time.monotonic() - last_probe >= MOUNT_POLL_S or m.state == "en mouvement":
                probed = await asyncio.to_thread(self._probe_mount_locked, cfg)
                if probed is not None:
                    last_probe = time.monotonic()
                    self.status.mount = m = probed
                    if probed.state == "connecte" and probed.ra_hours is not None:
                        controller.live = LivePosition(probed.azimuth_deg, probed.elevation_deg,
                                                       probed.ra_hours, probed.dec_deg, time.time())
            m.action = controller.action
            m.last_result = controller.last_result
            m.last_result_at = (datetime.datetime.fromtimestamp(controller.last_result_at, datetime.timezone.utc)
                                .isoformat(timespec="seconds") if controller.last_result_at else "")
            await self._broadcast()
            await asyncio.sleep(MOUNT_LIVE_S)

    async def _sdr_loop(self) -> None:
        while True:
            activity = "réception ADS-B" if adsb.running else "écoute radio" if radio.running or radio.scanning else ""
            if activity:
                # hackrf_info ne peut pas ouvrir la cle pendant la reception : on garde le dernier etat.
                self.status.sdr.hackrf_activity = activity
                self.status.sdr.hackrf_connected = True
            else:
                self.status.sdr = await asyncio.to_thread(probe_sdr)
            usb = await asyncio.to_thread(detect_usb)
            usb["checked_at"] = _now_iso()
            self.status.usb = usb
            await self._broadcast()
            await asyncio.sleep(SDR_POLL_S)

    def start(self) -> None:
        self._tasks = [asyncio.create_task(self._mount_loop()), asyncio.create_task(self._sdr_loop())]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()


controller = MountController(load_config)


def hackrf_busy() -> Optional[str]:
    """Raison pour laquelle le HackRF n'est pas disponible (capture du TUI en cours), sinon None."""
    try:
        import subprocess
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq hackrf_transfer.exe", "/NH"], capture_output=True,
                             text=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    if "hackrf_transfer" in out.lower():
        return "HackRF déjà utilisé : une capture (TUI) est en cours"
    return None


adsb = AdsbService(load_config, hackrf_busy, before_start=lambda: radio.stop())
radio = RadioService(hackrf_busy, before_start=adsb.stop,
                     store=FrequencyStore(ROOT / "data" / "frequencies"),
                     rds_names=RdsNames(ROOT / "data" / "rds_names.json"),
                     recordings=Recordings(ROOT / "data" / "recordings"))


def release_hackrf() -> None:
    adsb.stop()
    radio.stop()


hub = StatusHub()


async def lifespan(_: FastAPI):  # type: ignore[no-untyped-def]
    hub.start()
    yield
    await hub.stop()
    release_hackrf()


app = FastAPI(title="SatRX web", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])
passes_service = PassesService(ROOT / "data")
files = FilesService(ROOT, load_config)
capture = CaptureService(
    ROOT, load_config, TaskStore(ROOT / "data" / "scheduled_tasks.json"), controller,
    satellite_for=passes_service.satellite, on_before_capture=release_hackrf,
    decode=lambda path: files.start_decode(path.name),
    antenna=lambda: antennas.connected(),
)
antennas = AntennaStore(ROOT / "data" / "antennas.json")
app.include_router(make_router(passes_service, asyncio.to_thread,
                               annotate=lambda passes: annotate_antenna(antennas, passes)))
app.include_router(make_antennas_router(antennas, hackrf_busy, release_hackrf))
gnss = GnssService(ROOT / "data", load_config, hackrf_busy, release_hackrf)
app.include_router(make_gnss_router(gnss, asyncio.to_thread))
app.include_router(make_adsb_router(adsb))
app.include_router(make_radio_router(radio))
app.include_router(make_capture_router(capture))
app.include_router(make_files_router(files))
app.include_router(make_config_router(CONFIG_PATH))


@app.get("/api/status")
def get_status() -> dict[str, Any]:
    return hub.snapshot()


@app.websocket("/ws/status")
async def ws_status(ws: WebSocket) -> None:
    await ws.accept()
    hub.clients.add(ws)
    await ws.send_json(hub.snapshot())
    try:
        while True:
            await ws.receive_text()  # garde la connexion ouverte ; le client n'envoie rien d'utile
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)


@app.websocket("/ws/radio")
async def ws_radio(ws: WebSocket) -> None:
    """Son de l'ecoute en cours (PCM 16 bits, 16 kHz) et etat JSON intercale."""
    await ws.accept()
    q = radio.subscribe(asyncio.get_running_loop())
    try:
        await ws.send_json(radio.snapshot())
        while True:
            try:
                item = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                item = radio.snapshot()  # rien a jouer : l'etat sert aussi a detecter un client parti
            if isinstance(item, bytes):
                await ws.send_bytes(item)
            else:
                await ws.send_json(item)
    except Exception:  # client parti (deconnexion detectee a l'envoi, sous une forme ou une autre)
        pass
    finally:
        radio.unsubscribe(q)


class GotoBody(BaseModel):
    azimuth_deg: float
    elevation_deg: float


class JogBody(BaseModel):
    d_azimuth_deg: float = 0.0
    d_elevation_deg: float = 0.0


def _accepted(ok: bool) -> dict[str, Any]:
    if not ok:
        raise HTTPException(409, "monture occupee : un deplacement est deja en cours (ou position inconnue)")
    return {"accepted": True, "action": controller.action}


@app.post("/api/mount/goto")
def mount_goto(body: GotoBody) -> dict[str, Any]:
    return _accepted(controller.goto(body.azimuth_deg, body.elevation_deg))


@app.post("/api/mount/jog")
def mount_jog(body: JogBody) -> dict[str, Any]:
    return _accepted(controller.jog(body.d_azimuth_deg, body.d_elevation_deg))


@app.post("/api/mount/home")
def mount_home() -> dict[str, Any]:
    return _accepted(controller.home())


@app.post("/api/mount/stop")
def mount_stop() -> dict[str, Any]:
    return {"result": controller.stop()}
