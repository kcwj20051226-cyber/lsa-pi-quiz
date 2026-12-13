"""Non-blocking thread-safe audio playback queue for Raspberry Pi 3.5mm jack.

Supports:
- Local WAV sound effects via ALSA `aplay` (Phase 5A-1)
- Reserved TTS speech interface via `espeak-ng` (Phase 5B)
"""

from __future__ import annotations

import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from app.db import get_setting, set_setting
from app.generate_sounds import SOUNDS_DIR, generate_all_sounds

logger = logging.getLogger(__name__)

VALID_SOUNDS = ("correct", "wrong", "tick", "lock", "finish")
MUTE_SETTING_KEY = "audio_muted"


def _detect_alsa_device() -> str | None:
    """Prefer explicit env var, then Pi 3.5mm Headphones card if available."""
    env_dev = os.environ.get("QUIZ_ALSA_DEVICE", "").strip()
    if env_dev:
        return env_dev

    cards_path = Path("/proc/asound/cards")
    if cards_path.exists():
        try:
            text = cards_path.read_text(encoding="utf-8", errors="ignore")
            if "Headphones" in text:
                return "plughw:Headphones,0"
        except OSError:
            pass
    return None


class AudioQueueWorker:
    """Background daemon thread that plays queued audio items without blocking HTTP."""

    def __init__(self) -> None:
        self._queue: queue.Queue[tuple[str, str, str]] = queue.Queue(maxsize=16)
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._ensure_sounds()

    def _ensure_sounds(self) -> None:
        try:
            missing = any(not (SOUNDS_DIR / f"{name}.wav").exists() for name in VALID_SOUNDS)
            if missing:
                generate_all_sounds(SOUNDS_DIR)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Failed to generate WAV sounds: %s", exc)

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._run, name="lsa-audio-worker", daemon=True
                )
                self._worker.start()

    def is_muted(self) -> bool:
        try:
            return get_setting(MUTE_SETTING_KEY, "0") == "1"
        except Exception:
            return False

    def set_muted(self, muted: bool) -> bool:
        set_setting(MUTE_SETTING_KEY, "1" if muted else "0")
        return muted

    def play_sound(self, name: str, *, force: bool = False) -> bool:
        """Enqueue a named WAV sound effect (non-blocking)."""
        if name not in VALID_SOUNDS:
            return False
        if not force and self.is_muted():
            return False

        wav_path = SOUNDS_DIR / f"{name}.wav"
        if not wav_path.exists():
            self._ensure_sounds()
            if not wav_path.exists():
                return False

        self._ensure_worker()
        try:
            self._queue.put_nowait(("wav", str(wav_path), ""))
            return True
        except queue.Full:
            # Drop excess sounds gracefully so queue never grows unbounded
            return False

    def speak(self, text: str, lang: str = "zh", *, force: bool = False) -> bool:
        """Reserved non-blocking TTS interface for Phase 5B (espeak-ng)."""
        cleaned = str(text or "").strip()
        if not cleaned:
            return False
        if not force and self.is_muted():
            return False

        self._ensure_worker()
        try:
            self._queue.put_nowait(("tts", cleaned, lang))
            return True
        except queue.Full:
            return False

    def status(self) -> dict[str, object]:
        return {
            "muted": self.is_muted(),
            "platform": sys.platform,
            "aplay_available": shutil.which("aplay") is not None,
            "espeak_available": shutil.which("espeak-ng") is not None,
            "alsa_device": _detect_alsa_device() or "default",
            "available_sounds": list(VALID_SOUNDS),
        }

    def _run(self) -> None:
        while True:
            kind, payload, extra = self._queue.get()
            try:
                if kind == "wav":
                    self._play_wav_sync(payload)
                elif kind == "tts":
                    self._speak_sync(payload, extra)
            except Exception as exc:  # pragma: no cover - never kill worker thread
                logger.warning("Audio worker error (%s): %s", kind, exc)
            finally:
                self._queue.task_done()

    def _play_wav_sync(self, wav_path: str) -> None:
        aplay = shutil.which("aplay")
        if not aplay:
            # Gracefully skip on Windows or systems without alsa-utils
            return

        device = _detect_alsa_device()
        cmd = [aplay, "-q"]
        if device:
            cmd.extend(["-D", device])
        cmd.append(wav_path)

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    def _speak_sync(self, text: str, lang: str) -> None:
        espeak = shutil.which("espeak-ng")
        if not espeak:
            return
        proc = subprocess.Popen(
            [espeak, "-v", lang, "-s", "155", text],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


audio_player = AudioQueueWorker()
