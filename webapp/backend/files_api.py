"""Onglets Decodage, Securite et Archives : enregistrements IQ, decodage LRPT, entropie, images.

Decodage : lance le vrai pipeline (scripts/decode_lrpt.py, run_pipeline) dans un
processus separe et suit son journal ; les images PNG vont dans data/processed.
Securite et Archives reprennent les fonctions satrx du TUI (detect_protocol,
check_image_readability, classify_encoding, scan_recordings, write_report).
"""
from __future__ import annotations

import math
import os
import re
import subprocess
import sys
import threading
import time
from collections import Counter, deque
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from satrx.dashboard.report import write_report
from satrx.dashboard.scan import scan_recordings
from satrx.tui.protocol import check_image_readability, classify_encoding, detect_protocol

IQ_EXTENSIONS = (".cs8", ".iq")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg")

# Constats du rapport d'audit (docs/audit_b8_lab_report.md), comme le panneau du TUI.
B8_FINDINGS = [
    {"id": "FIND-01", "title": "Cryptanalyse A5/GMR-1", "severity": "CRITIQUE"},
    {"id": "FIND-02", "title": "Clonage IMSI", "severity": "HAUTE"},
    {"id": "FIND-03", "title": "Replay session", "severity": "HAUTE"},
    {"id": "FIND-05", "title": "Absence MAC", "severity": "HAUTE"},
    {"id": "FIND-04", "title": "Billing gap", "severity": "MOYENNE"},
    {"id": "FIND-06", "title": "Taps A5/GMR-1 documentés", "severity": "INFO"},
]

# Etapes du pipeline, reperees dans le journal de scripts/decode_lrpt.py.
DECODE_STEPS = [
    ("load", "Chargement IQ", "Chargement IQ"),
    ("freq", "Correction de fréquence", "Correction frequence"),
    ("costas", "Boucle de Costas (porteuse)", "Costas loop"),
    ("timing", "Recouvrement du rythme symbole", "Recouvrement timing"),
    ("asm", "Synchro trame (ASM 0x1ACFFC1D)", "Recherche ASM"),
    ("frames", "Viterbi + Reed-Solomon", "Decodage frames"),
    ("ccsds", "Paquets CCSDS", "Extraction paquets"),
    ("image", "Reconstruction des images", "Reconstruction image"),
    ("end", "Terminé", "Duree totale pipeline"),
]


def _shannon(data: bytes) -> float:
    if not data:
        return 0.0
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in Counter(data).values())


class FilesService:
    def __init__(self, root: Path, config: Callable[[], dict[str, Any]]) -> None:
        self.root = root
        self._config = config
        self.decode_proc: Optional[subprocess.Popen[str]] = None
        self.decode_log: deque[str] = deque(maxlen=400)
        self.decode_file: Optional[str] = None
        self.decode_started: Optional[float] = None
        self.decode_finished: Optional[float] = None
        self.decode_returncode: Optional[int] = None
        self.decode_images: list[str] = []
        self._lock = threading.Lock()

    # --- dossiers -----------------------------------------------------------
    @property
    def raw_dir(self) -> Path:
        return self.root / self._config().get("raw_dir", "data/raw")

    @property
    def processed_dir(self) -> Path:
        return self.root / self._config().get("processed_dir", "data/processed")

    def _safe(self, folder: Path, name: str) -> Path:
        path = (folder / name).resolve()
        if path.parent != folder.resolve() or not path.is_file():
            raise HTTPException(404, f"fichier introuvable : {name}")
        return path

    def iq_path(self, name: str) -> Path:
        return self._safe(self.raw_dir, name)

    def image_path(self, name: str) -> Path:
        return self._safe(self.processed_dir, name)

    # --- liste des enregistrements -----------------------------------------
    def images_for(self, iq_name: str) -> list[str]:
        stem = Path(iq_name).stem
        if not self.processed_dir.is_dir():
            return []
        return sorted(p.name for p in self.processed_dir.iterdir()
                      if p.suffix.lower() in IMAGE_EXTENSIONS and p.name.startswith(stem))

    def recordings(self) -> dict[str, Any]:
        raw = self.raw_dir
        records = {}
        try:
            for rec in scan_recordings(raw, self.processed_dir if self.processed_dir.is_dir() else None):
                records[Path(rec.iq_file).name] = rec
        except ValueError:
            pass
        items = []
        total = 0
        files = sorted((p for p in raw.iterdir() if p.suffix in IQ_EXTENSIONS), reverse=True) if raw.is_dir() else []
        for p in files:
            size = p.stat().st_size
            total += size
            rec = records.get(p.name)
            proto = detect_protocol(Path(str(p) + ".json"))
            images = self.images_for(p.name)
            readability = None
            if images:
                r = check_image_readability(self.processed_dir / images[0])
                readability = {"readable": r.readable, "status": r.status, "entropy": r.entropy}
            items.append({
                "name": p.name, "size_bytes": size,
                "satellite_name": rec.satellite_name if rec else None,
                "start_time_utc": rec.start_time_utc if rec else None,
                "center_freq_hz": rec.center_freq_hz if rec else None,
                "sample_rate_hz": rec.sample_rate_hz if rec else None,
                "duration_s": rec.duration_s if rec else None,
                "gain_db": rec.gain_db if rec else None,
                "has_sidecar": rec is not None,
                "protocol": None if proto is None else {
                    "name": proto.name, "modulation": proto.modulation, "fec": proto.fec,
                    "frame_sync": proto.frame_sync, "center_freq_mhz": proto.center_freq_mhz},
                "images": images, "readability": readability,
            })
        n_images = sum(1 for p in self.processed_dir.iterdir() if p.suffix.lower() in IMAGE_EXTENSIONS) \
            if self.processed_dir.is_dir() else 0
        return {"raw_dir": str(raw.relative_to(self.root)) if raw.is_relative_to(self.root) else str(raw),
                "processed_dir": str(self.processed_dir.relative_to(self.root))
                if self.processed_dir.is_relative_to(self.root) else str(self.processed_dir),
                "total_bytes": total, "image_count": n_images, "recordings": items}

    # --- decodage -------------------------------------------------------------
    @property
    def decoding(self) -> bool:
        return self.decode_proc is not None and self.decode_proc.poll() is None

    def start_decode(self, name: str, offset_mb: int = 0, chunk_mb: int = 50, max_frames: int = 200) -> None:
        with self._lock:
            if self.decoding:
                raise HTTPException(409, "un décodage est déjà en cours")
            path = self.iq_path(name)
            self.processed_dir.mkdir(parents=True, exist_ok=True)
            cmd = [sys.executable, "-u", str(self.root / "scripts" / "decode_lrpt.py"), str(path),
                   "--offset-mb", str(offset_mb), "--chunk-mb", str(chunk_mb),
                   "--max-frames", str(max_frames), "--out-dir", str(self.processed_dir)]
            env = dict(os.environ, PYTHONPATH=str(self.root / "src"), PYTHONIOENCODING="utf-8")
            self.decode_log.clear()
            self.decode_file, self.decode_started = name, time.time()
            self.decode_finished = self.decode_returncode = None
            self.decode_images = []
            self.decode_proc = subprocess.Popen(cmd, cwd=self.root, env=env, stdout=subprocess.PIPE,
                                                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                                errors="replace", bufsize=1,
                                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            threading.Thread(target=self._follow, args=(self.decode_proc,), daemon=True).start()

    def _follow(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                self.decode_log.append(re.sub(r"^\d\d:\d\d:\d\d \[INFO\] ", "", line))
        proc.wait()
        self.decode_returncode = proc.returncode
        self.decode_finished = time.time()
        if self.decode_file:
            self.decode_images = self.images_for(self.decode_file)

    def stop_decode(self) -> None:
        if self.decoding:
            assert self.decode_proc is not None
            self.decode_proc.terminate()
            self.decode_log.append("✗ Décodage interrompu")

    def decode_state(self) -> dict[str, Any]:
        log = list(self.decode_log)
        steps = []
        reached = -1
        for i, (_key, _label, marker) in enumerate(DECODE_STEPS):
            if any(marker in line for line in log):
                reached = i
        # Le script sort avec le code 0 meme sans trame : on repere ses lignes [ERROR].
        failed = (not self.decoding and self.decode_returncode not in (None, 0)) or any("[ERROR]" in l for l in log)
        for i, (key, label, _marker) in enumerate(DECODE_STEPS):
            if i < reached:
                state = "ok"
            elif i == reached:
                state = "run" if self.decoding else ("bad" if failed else "ok")
            else:
                state = "todo"
            steps.append({"key": key, "label": label, "state": state})
        frames = None
        for line in reversed(log):
            m = re.search(r"Decodage : (\d+) OK / (\d+) total, (\d+) corrections RS", line)
            if m:
                frames = {"ok": int(m.group(1)), "total": int(m.group(2)), "rs_corrections": int(m.group(3))}
                break
        warnings = [line for line in log if line.startswith("⚠") or "[WARNING]" in line or "[ERROR]" in line]
        return {"running": self.decoding, "failed": failed, "file": self.decode_file, "started_at": self.decode_started,
                "finished_at": self.decode_finished, "returncode": self.decode_returncode,
                "steps": steps, "frames": frames, "warnings": warnings[-6:], "log": log[-200:],
                "images": self.decode_images if not self.decoding else []}

    # --- securite -----------------------------------------------------------
    def analyze(self, name: str, kind: str) -> dict[str, Any]:
        path = self.iq_path(name) if kind == "iq" else self.image_path(name)
        data = path.read_bytes()[:1_000_000]
        global_e = _shannon(data)
        label, _style = classify_encoding(global_e)
        blocks = []
        for i in range(min(8, math.ceil(len(data) / 65536))):
            chunk = data[i * 65536:(i + 1) * 65536]
            e = _shannon(chunk)
            blocks.append({"index": i, "offset": i * 65536, "entropy": round(e, 3), "label": classify_encoding(e)[0]})
        proto = detect_protocol(Path(str(path) + ".json")) if kind == "iq" else None
        encrypted = None
        if proto is not None:
            encrypted = "faible (A5/GMR-1, cf. FIND-01)" if "GMR" in proto.name else "absent (diffusion en clair)"
        return {"name": name, "kind": kind, "bytes_analyzed": len(data), "entropy": round(global_e, 3),
                "label": label, "blocks": blocks,
                "protocol": None if proto is None else {"name": proto.name, "modulation": proto.modulation,
                                                        "fec": proto.fec},
                "content_encryption": encrypted, "findings": B8_FINDINGS}

    def security_files(self) -> list[dict[str, str]]:
        out = []
        if self.raw_dir.is_dir():
            out += [{"name": p.name, "kind": "iq"} for p in sorted(self.raw_dir.iterdir(), reverse=True)
                    if p.suffix in IQ_EXTENSIONS]
        if self.processed_dir.is_dir():
            out += [{"name": p.name, "kind": "image"} for p in sorted(self.processed_dir.iterdir(), reverse=True)
                    if p.suffix.lower() in IMAGE_EXTENSIONS]
        return out

    # --- archives -----------------------------------------------------------
    def build_report(self) -> str:
        self.processed_dir.mkdir(parents=True, exist_ok=True)
        records = scan_recordings(self.raw_dir, self.processed_dir)
        out = self.processed_dir / "dashboard.html"
        write_report(records, out)
        return out.name


class DecodeBody(BaseModel):
    name: str
    offset_mb: int = 0
    chunk_mb: int = 50
    max_frames: int = 200


class AnalyzeBody(BaseModel):
    name: str
    kind: str = "iq"


def make_router(service: FilesService) -> APIRouter:
    r = APIRouter(prefix="/api")

    @r.get("/recordings")
    def recordings() -> dict[str, Any]:
        return service.recordings()

    @r.get("/images/{name}")
    def image(name: str) -> FileResponse:
        return FileResponse(service.image_path(name))

    @r.get("/decode")
    def decode_state() -> dict[str, Any]:
        return service.decode_state()

    @r.post("/decode/start")
    def decode_start(body: DecodeBody) -> dict[str, Any]:
        service.start_decode(body.name, max(0, body.offset_mb), max(1, min(400, body.chunk_mb)),
                             max(1, min(5000, body.max_frames)))
        return {"started": True}

    @r.post("/decode/stop")
    def decode_stop() -> dict[str, Any]:
        service.stop_decode()
        return {"stopped": True}

    @r.get("/security/files")
    def security_files() -> list[dict[str, str]]:
        return service.security_files()

    @r.post("/security/analyze")
    def analyze(body: AnalyzeBody) -> dict[str, Any]:
        if body.kind not in ("iq", "image"):
            raise HTTPException(422, "kind doit valoir iq ou image")
        return service.analyze(body.name, body.kind)

    @r.post("/archives/report")
    def report() -> dict[str, Any]:
        return {"file": service.build_report()}

    @r.get("/archives/report")
    def report_file() -> FileResponse:
        return FileResponse(service.image_path("dashboard.html"), media_type="text/html")

    return r
