"""Text-to-speech with Piper (https://github.com/OHF-Voice/piper1-gpl): free, offline, neural.

Install once:
  pip3 install --user piper-tts
  python3 -m piper.download_voices --download-dir voices en_US-lessac-medium

`Speech.wav(text)` returns WAV bytes (cached), or None when Piper/voice is missing,
in which case the dashboard falls back to the browser's own voice.
"""
from __future__ import annotations

import io
import re
import threading
import wave
from collections import OrderedDict
from pathlib import Path

DEFAULT_VOICE_DIR = Path(__file__).resolve().parents[4] / "voices"
DEFAULT_VOICE = "en_US-lessac-medium"

PIECE_LETTERS = {"K": "king", "Q": "queen", "R": "rook", "B": "bishop", "N": "knight"}


def speakable(text: str) -> str:
    """Make chess text read naturally: 'g8' -> 'G 8', 'Nf3' -> 'knight F 3', 'O-O' -> 'castles'."""
    text = re.sub(r"\bO-O-O\b", "castles queenside", text)
    text = re.sub(r"\bO-O\b", "castles kingside", text)
    text = re.sub(r"\b([KQRBN])x?([a-h])([1-8])\b", lambda m: f"{PIECE_LETTERS[m.group(1)]} {m.group(2).upper()} {m.group(3)}", text)
    text = re.sub(r"\b([a-h])([1-8])\b", lambda m: f"{m.group(1).upper()} {m.group(2)}", text)
    return text


class Speech:
    def __init__(self, voice_dir: Path | str = DEFAULT_VOICE_DIR, voice: str = DEFAULT_VOICE,
                 length_scale: float = 1.05, cache_size: int = 64):
        self.model_path = Path(voice_dir) / f"{voice}.onnx"
        self.voice_name = voice
        self.length_scale = length_scale       # >1 = a little slower, clearer over lab noise
        self._voice = None
        self._error = ""
        self._lock = threading.Lock()
        self._cache: OrderedDict[str, bytes] = OrderedDict()
        self._cache_size = cache_size

    def _load(self) -> bool:
        if self._voice is not None:
            return True
        if self._error:
            return False
        try:
            from piper import PiperVoice  # imported lazily: optional dependency
        except ImportError:
            self._error = "piper-tts not installed (pip3 install --user piper-tts)"
            return False
        if not self.model_path.exists():
            self._error = f"voice model missing: {self.model_path}"
            return False
        try:
            self._voice = PiperVoice.load(str(self.model_path))
        except Exception as e:  # corrupt model, onnxruntime problem, ...
            self._error = f"could not load voice: {e}"
            return False
        return True

    @property
    def available(self) -> bool:
        with self._lock:
            return self._load()

    @property
    def name(self) -> str:
        return f"Piper · {self.voice_name}" if self.available else ""

    @property
    def error(self) -> str:
        return self._error

    def wav(self, text: str) -> bytes | None:
        text = " ".join(text.split())[:300]
        if not text:
            return None
        with self._lock:
            if text in self._cache:
                self._cache.move_to_end(text)
                return self._cache[text]
            if not self._load():
                return None
            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                self._synthesize(speakable(text), w)
            data = buf.getvalue()
            self._cache[text] = data
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
            return data

    def _synthesize(self, text: str, w: wave.Wave_write) -> None:
        try:
            from piper import SynthesisConfig
            self._voice.synthesize_wav(text, w, syn_config=SynthesisConfig(length_scale=self.length_scale))
        except ImportError:  # older piper-tts without SynthesisConfig
            self._voice.synthesize_wav(text, w)
