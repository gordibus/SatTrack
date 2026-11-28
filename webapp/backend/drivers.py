"""Detection des peripheriques USB et de leurs pilotes Windows (lecture seule).

Interroge le gestionnaire de peripheriques (CIM Win32_PnPEntity / Win32_PnPSignedDriver)
via PowerShell : adaptateur USB-serie FTDI de la monture, HackRF One, cle RTL-SDR.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

# (cle, libelle, motif sur le DeviceID)
WATCHED = [
    ("mount_adapter", "Adaptateur USB-série de la monture (FTDI)", r"VID_0403[&+]PID_6001"),
    ("hackrf", "HackRF One", r"VID_1D50&PID_6089"),
    ("rtlsdr", "Clé RTL-SDR", r"VID_0BDA&PID_(2838|2832)"),
]

# Codes d'erreur du gestionnaire de peripheriques les plus courants.
CM_ERRORS = {
    1: "mal configuré", 10: "ne peut pas démarrer", 22: "désactivé", 24: "absent ou mal installé",
    28: "pilote non installé", 31: "pilote en erreur", 43: "erreur signalée par le périphérique",
    45: "débranché", 52: "signature du pilote refusée",
}

_PS = r"""
$re = '{pattern}'
$ent = @(Get-CimInstance Win32_PnPEntity | Where-Object {{ $_.DeviceID -match $re }} |
  Select-Object Name, DeviceID, Status, ConfigManagerErrorCode, Manufacturer, PNPClass)
$drv = @(Get-CimInstance Win32_PnPSignedDriver | Where-Object {{ $_.DeviceID -match $re }} |
  Select-Object DeviceID, DriverVersion, DriverProviderName, InfName,
    @{{n='DriverDate';e={{ if ($_.DriverDate) {{ $_.DriverDate.ToString('yyyy-MM-dd') }} }}}})
@{{ entities = $ent; drivers = $drv }} | ConvertTo-Json -Depth 4 -Compress
"""


@dataclass
class Driver:
    provider: str = ""
    version: str = ""
    date: str = ""
    inf: str = ""


@dataclass
class UsbDevice:
    key: str
    label: str
    present: bool = False
    name: str = ""
    working: bool = False
    problem: str = ""
    port: Optional[str] = None
    driver: Optional[Driver] = None
    nodes: list[str] = field(default_factory=list)


def _query(timeout_s: float) -> dict[str, list[dict[str, Any]]]:
    pattern = "|".join(p for _, _, p in WATCHED)
    script = _PS.format(pattern=pattern)
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, timeout=timeout_s, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    text = out.stdout.decode("utf-8", errors="replace").strip() or "{}"
    data = json.loads(text)
    as_list = lambda v: v if isinstance(v, list) else ([v] if v else [])  # noqa: E731
    return {"entities": as_list(data.get("entities")), "drivers": as_list(data.get("drivers"))}


def detect_usb(timeout_s: float = 15.0) -> dict[str, Any]:
    """Etat de chaque peripherique surveille ; 'supported' False hors Windows."""
    if sys.platform != "win32":
        return {"supported": False, "devices": [], "error": "détection des pilotes disponible sous Windows seulement"}
    try:
        data = _query(timeout_s)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return {"supported": True, "devices": [], "error": f"gestionnaire de périphériques injoignable : {exc}"}

    drivers = {d.get("DeviceID", ""): d for d in data["drivers"]}
    devices = []
    for key, label, pattern in WATCHED:
        dev = UsbDevice(key=key, label=label)
        nodes = [e for e in data["entities"] if re.search(pattern, e.get("DeviceID") or "", re.I)]
        if nodes:
            dev.present = True
            dev.nodes = [n.get("Name") or "" for n in nodes]
            codes = [int(n.get("ConfigManagerErrorCode") or 0) for n in nodes]
            bad = next((c for c in codes if c), 0)
            dev.working = bad == 0
            dev.problem = "" if bad == 0 else CM_ERRORS.get(bad, f"code d'erreur {bad}")
            # Le noeud le plus specifique (port COM pour le FTDI) donne le nom et le pilote.
            main = next((n for n in nodes if (n.get("PNPClass") or "") == "Ports"), nodes[0])
            dev.name = main.get("Name") or ""
            m = re.search(r"\((COM\d+)\)", dev.name)
            dev.port = m.group(1) if m else None
            d = drivers.get(main.get("DeviceID", "")) or next(
                (drivers[n.get("DeviceID", "")] for n in nodes if n.get("DeviceID", "") in drivers), None)
            if d:
                dev.driver = Driver(provider=d.get("DriverProviderName") or "", version=d.get("DriverVersion") or "",
                                    date=d.get("DriverDate") or "", inf=d.get("InfName") or "")
            elif dev.working is False and not dev.problem:
                dev.problem = "aucun pilote"
        devices.append(asdict(dev))
    return {"supported": True, "devices": devices, "error": None}


if __name__ == "__main__":
    print(json.dumps(detect_usb(), indent=2, ensure_ascii=False))
