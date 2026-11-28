"""Reception continue d'un canal (AM, FM etroite ou FM large) : hackrf_transfer -> demodulateur -> audio 16 kHz."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from typing import Callable, Optional

import numpy as np

from satrx.adsb.receiver import CrlfUndo, _explain
from satrx.radio.am import AUDIO_RATE_HZ, INPUT_RATE_HZ, AmDemodulator, NoiseReducer, OutputGain, Squelch
from satrx.radio.fm import FmDemodulator

MODES = ("am", "nfm", "wfm")

TUNE_OFFSET_HZ = 250_000  # le HackRF est accorde a cote : sa raie centrale tombe hors du canal
CHUNK_BYTES = 2 * 65_536  # ~33 ms a 2 MS/s : latence faible pour l'ecoute


def hackrf_command(center_hz: int, lna_db: int, vga_db: int, amp: bool,
                   executable: str = "hackrf_transfer") -> list[str]:
    return [executable, "-r", "-", "-f", str(center_hz), "-s", str(INPUT_RATE_HZ),
            "-l", str(lna_db), "-g", str(vga_db), "-a", "1" if amp else "0"]


class RadioReceiver:
    """Ecoute freq_hz et appelle on_audio(pcm_int16_bytes, signal_bruit_db, ouvert) a chaque bloc."""

    def __init__(self, freq_hz: int, on_audio: Callable[[bytes, float, bool], None], lna_db: int = 32,
                 vga_db: int = 30, amp: bool = False, squelch_db: float = 6.0, denoise: bool = True, mode: str = "am",
                 executable: str = "hackrf_transfer") -> None:
        if mode not in MODES:
            raise ValueError(f"mode inconnu : {mode}")
        self.mode = mode
        self.freq_hz = int(round(freq_hz))
        self._center = self.freq_hz + TUNE_OFFSET_HZ
        self._cmd = hackrf_command(self._center, lna_db, vga_db, amp, executable)
        self._on_audio = on_audio
        self.squelch = Squelch(squelch_db)
        self.denoise = denoise  # modifiable en cours d'ecoute
        self.snr_db = 0.0  # rapport signal/bruit du canal
        self.rds = None
        self.samples_out = 0  # echantillons audio produits depuis le demarrage
        self.error: Optional[str] = None
        self.started_at: Optional[float] = None
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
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
        offset = self.freq_hz - self._center
        demod = AmDemodulator(offset) if self.mode == "am" else FmDemodulator(offset, self.mode)
        self.rds = getattr(demod, "rds", None)  # RDS en FM large uniquement
        gain = OutputGain()
        reducer = NoiseReducer()
        undo = CrlfUndo() if sys.platform == "win32" else None
        odd = b""
        try:
            while not self._stop.is_set():
                raw = self._proc.stdout.read(CHUNK_BYTES)
                if not raw:
                    if not self._stop.is_set():
                        time.sleep(0.3)
                        self.error = _explain("\n".join(self._stderr_tail))
                    break
                raw = odd + (undo.feed(raw) if undo else raw)
                cut = len(raw) // 2 * 2
                raw, odd = raw[:cut], raw[cut:]
                iq8 = np.frombuffer(raw, dtype=np.int8).astype(np.float32).view(np.complex64)
                audio, self.snr_db = demod.process(iq8.astype(np.complex128) / 128.0)
                if len(audio) == 0:
                    continue
                is_open = self.squelch.update(self.snr_db, len(audio) / AUDIO_RATE_HZ)
                cleaned = reducer.process(audio)  # tourne toujours : son estimation du bruit reste a jour
                audio = cleaned if self.denoise else audio
                self.samples_out += len(audio)
                pcm = (gain.apply(audio, self.snr_db, is_open) * 32767).astype("<i2")
                self._on_audio(pcm.tobytes(), self.snr_db, is_open)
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
