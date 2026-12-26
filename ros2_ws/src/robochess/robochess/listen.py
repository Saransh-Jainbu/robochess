"""Microphone -> text for Voice Mode (offline, Vosk). Say "e two to e four", "knight to f three", "castle kingside".

Needs `pip install vosk` and a Vosk model folder in <repo>/models/ (see docs); without them `start()`
reports why instead of failing. Only chess words are recognised (a grammar), which makes it far more
reliable than free dictation.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from .core.voice_parser import FILE_WORDS, PIECE_WORDS, RANK_WORDS

MODELS = Path(__file__).resolve().parents[4] / "models"
EXTRA = ["to", "takes", "captures", "castle", "kingside", "queenside", "short", "long", "move", "x",
         "side", "king", "queen", "promote", "promotes", "equals", "[unk]"]


def vocabulary() -> list[str]:
    words = set(FILE_WORDS) | set(RANK_WORDS) | set(PIECE_WORDS) | set(EXTRA)
    missing = {"aitch", "kingside", "queenside"}               # not in the small model (say "king side", "queen side")
    return sorted(w for w in words if w.isalpha() and w not in missing or w == "[unk]")


WHISPER_MODEL = "small.en"
WHISPER_PROMPT = ("Chess moves. Pawn e2 to e4. Knight g1 to f3. Bishop to c4. Rook a1 to d1. Queen takes d5. "
                  "King to e2. Castle king side. Castle queen side. b7 to b5. g8 to f6.")


def whisper_dir() -> Path:
    return MODELS / f"faster-whisper-{WHISPER_MODEL}"


def whisper_ready() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return (whisper_dir() / "model.bin").exists()


class Listener:
    def __init__(self, on_text, on_status=None, is_muted=None):
        self.on_text, self.on_status = on_text, on_status or (lambda s: None)
        self.is_muted = is_muted or (lambda: False)         # True while the robot is speaking: ignore the mic
        self.engine = ""
        self._stop = threading.Event()
        self._proc = None
        self._thread = None
        self.error = ""

    @staticmethod
    def model_dir() -> Path | None:
        found = sorted(p for p in MODELS.glob("vosk-model*") if p.is_dir()) if MODELS.exists() else []
        return found[0] if found else None

    def start(self) -> bool:
        if whisper_ready():
            self.engine, self.error = "whisper", ""
            self._stop.clear()
            self._thread = threading.Thread(target=self._run_whisper, daemon=True)
            self._thread.start()
            return True
        self.engine = "vosk"
        try:
            import vosk                                     # noqa: F401
        except ImportError:
            self.error = "speech recognition is not installed (pip install vosk)"
            return False
        if self.model_dir() is None:
            self.error = f"no Vosk model in {MODELS}"
            return False
        self.error = ""
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._proc:
            self._proc.terminate()

    def _run(self) -> None:
        import vosk
        vosk.SetLogLevel(-1)
        rec = vosk.KaldiRecognizer(vosk.Model(str(self.model_dir())), 16000, json.dumps(vocabulary()))
        self._proc = subprocess.Popen(["arecord", "-q", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"],
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.on_status("listening")
        while not self._stop.is_set():
            data = self._proc.stdout.read(4000)
            if not data:
                self.error = "the microphone stopped"
                break
            if rec.AcceptWaveform(data):
                text = json.loads(rec.Result()).get("text", "").replace("[unk]", "").strip()
                if text:
                    self.on_text(text)
        self.on_status("off")

    # ----- Whisper: wait for a whole phrase (energy-based start/stop), then transcribe it -----
    def _run_whisper(self) -> None:
        from faster_whisper import WhisperModel
        try:
            model = WhisperModel(str(whisper_dir()), device="cpu", compute_type="int8", cpu_threads=8,
                                 local_files_only=True)
        except Exception as e:                              # noqa: BLE001
            self.error = f"could not load the Whisper model: {e}"
            return
        self._proc = subprocess.Popen(["arecord", "-q", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"],
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.on_status("listening")
        chunk = 480                                         # 30 ms
        floor, voiced, quiet = 150.0, 0, 0
        pre: list[np.ndarray] = []
        speech: list[np.ndarray] = []
        while not self._stop.is_set():
            data = self._proc.stdout.read(chunk * 2)
            if not data:
                self.error = "the microphone stopped"
                break
            x = np.frombuffer(data, dtype=np.int16)
            if self.is_muted():                             # our own voice: drop it and start fresh
                pre, speech, voiced, quiet = [], [], 0, 0
                continue
            level = float(np.sqrt(np.mean(x.astype(np.float32) ** 2))) if len(x) else 0.0
            loud = level > max(350.0, 3.0 * floor)
            if not speech:
                if not loud:
                    floor = 0.98 * floor + 0.02 * level     # learn the room's background noise
                pre = (pre + [x])[-10:]                     # keep 0.3 s before the voice starts
                voiced = voiced + 1 if loud else 0
                if voiced >= 3:
                    speech, quiet = list(pre), 0
                continue
            speech.append(x)
            quiet = 0 if loud else quiet + 1
            if quiet >= 27 or len(speech) > 270:            # 0.8 s of silence, or 8 s in all
                audio = np.concatenate(speech).astype(np.float32) / 32768.0
                pre, speech, voiced, quiet = [], [], 0, 0
                if len(audio) < 16000 * 0.5:
                    continue
                try:
                    segs, _ = model.transcribe(audio, language="en", beam_size=5, temperature=0.0,
                                               condition_on_previous_text=False, initial_prompt=WHISPER_PROMPT)
                    text = " ".join(sg.text.strip() for sg in segs).strip()
                except Exception as e:                      # noqa: BLE001
                    self.error = f"speech recognition failed: {e}"
                    continue
                if text and not self.is_muted():
                    self.on_text(text)
        self.on_status("off")
