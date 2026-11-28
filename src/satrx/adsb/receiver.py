"""Reception continue a 1090 MHz : hackrf_transfer -> demodulation -> decodage."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from typing import Callable, Optional

import numpy as np

from satrx.adsb.crc import fix_single_bit
from satrx.adsb.decode import AdsbMessage, parse
from satrx.adsb.demod import SAMPLE_RATE_HZ, StreamDemodulator

ADSB_FREQ_HZ = 1_090_000_000
CHUNK_BYTES = 2 * 262_144  # ~131 ms a 2 MS/s


class CrlfUndo:
    """Annule la conversion LF -> CRLF que la sortie standard de hackrf_transfer subit sous Windows.

    Chaque octet 0x0A du flux IQ y devient 0x0D 0x0A, ce qui decale I et Q. La conversion
    est reversible : on remplace 0D 0A par 0A, en gardant un 0D final pour le bloc suivant.
    """

    def __init__(self) -> None:
        self._pending = b""

    def feed(self, data: bytes) -> bytes:
        data = self._pending + data
        self._pending = b""
        if data.endswith(b"\r"):
            data, self._pending = data[:-1], b"\r"
        return data.replace(b"\r\n", b"\n")


class FrameDecoder:
    """parse() avec correction d'un bit faux, comme dump1090.

    Un message corrige n'est accepte que si son adresse a deja ete recue sans erreur :
    sur du bruit, la correction finit sinon par fabriquer des avions qui n'existent pas.
    """

    def __init__(self) -> None:
        self.known: set[str] = set()
        self.corrected = 0

    def decode(self, frame: bytes) -> Optional[AdsbMessage]:
        msg = parse(frame)
        if msg is not None:
            self.known.add(msg.icao)
            return msg
        fixed = fix_single_bit(frame)
        msg = parse(fixed) if fixed is not None else None
        if msg is not None and msg.icao in self.known:
            self.corrected += 1
            return msg
        return None


def hackrf_command(lna_db: int = 32, vga_db: int = 40, amp: bool = True,
                   executable: str = "hackrf_transfer") -> list[str]:
    return [executable, "-r", "-", "-f", str(ADSB_FREQ_HZ), "-s", str(SAMPLE_RATE_HZ),
            "-l", str(lna_db), "-g", str(vga_db), "-a", "1" if amp else "0"]


class AdsbReceiver:
    """Lance hackrf_transfer et appelle on_message pour chaque message ADS-B valide."""

    def __init__(self, on_message: Callable[[AdsbMessage], None], lna_db: int = 32, vga_db: int = 40,
                 amp: bool = True, executable: str = "hackrf_transfer") -> None:
        self._cmd = hackrf_command(lna_db, vga_db, amp, executable)
        self._on_message = on_message
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.error: Optional[str] = None
        self.frames_seen = 0      # preambules + format DF17/18 (avant CRC)
        self.frames_valid = 0     # CRC correct (eventuellement apres correction d'un bit)
        self._frames = FrameDecoder()
        self.started_at: Optional[float] = None
        self.signal_level = 0.0   # moyenne |IQ| du dernier bloc (0-181)
        self._stderr_tail: list[str] = []

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self.error = None
        self._proc = subprocess.Popen(self._cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.started_at = time.time()
        # hackrf_transfer ecrit ses statistiques sur stderr chaque seconde : il faut
        # vider ce tuyau en continu, sinon il se bloque une fois plein.
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _drain_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        for line in iter(self._proc.stderr.readline, b""):
            self._stderr_tail.append(line.decode("utf-8", "replace").rstrip())
            del self._stderr_tail[:-20]

    def _run(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        demod = StreamDemodulator()
        undo = CrlfUndo() if sys.platform == "win32" else None
        odd = b""  # octet I en attente de son Q
        try:
            while not self._stop.is_set():
                raw = self._proc.stdout.read(CHUNK_BYTES)
                if not raw:
                    if not self._stop.is_set():
                        time.sleep(0.3)  # laisse arriver les dernieres lignes de stderr
                        self.error = _explain("\n".join(self._stderr_tail))
                    break
                raw = odd + (undo.feed(raw) if undo else raw)
                cut = len(raw) // 2 * 2
                raw, odd = raw[:cut], raw[cut:]
                iq = np.frombuffer(raw, dtype=np.int8)
                self.signal_level = float(np.abs(iq[:4096].astype(np.float32)).mean()) if len(iq) else 0.0
                for frame in demod.feed(iq):
                    self.frames_seen += 1
                    msg = self._frames.decode(frame)
                    if msg is not None:
                        self.frames_valid += 1
                        self._on_message(msg)
        finally:
            self._kill()

    def _kill(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()

    def stop(self) -> None:
        self._stop.set()
        self._kill()
        if self._thread is not None:
            self._thread.join(timeout=5)


def _explain(stderr: str) -> str:
    text = stderr.strip().splitlines()
    low = stderr.lower()
    if "not found" in low or "no hackrf" in low:
        return "HackRF introuvable (débranché ?)"
    if "busy" in low or "resource" in low or "access" in low:
        return "HackRF déjà utilisé (capture en cours ?)"
    return text[-1] if text else "hackrf_transfer s'est arrêté"
