"""Non-blocking thread-safe audio playback queue for Raspberry Pi 3.5mm jack.

Supports:
- Local WAV sound effects via ALSA `aplay` (Phase 5A-1 / 5A-2)
- Offline TTS speech via `espeak-ng --stdout | aplay -D <device>` (Phase 5B)
"""

from __future__ import annotations

from collections import deque
import logging
import os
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
MAX_PENDING_TTS = 3
MAX_QUEUE_ITEMS = 20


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
    """Background daemon thread that plays queued WAV/TTS items without blocking HTTP."""

    def __init__(self) -> None:
        self._items: deque[tuple[str, str, str]] = deque()
        self._cond = threading.Condition()
        self._worker: threading.Thread | None = None
        self._ensure_sounds()

    def _ensure_sounds(self) -> None:
        try:
            missing = any(not (SOUNDS_DIR / f"{name}.wav").exists() for name in VALID_SOUNDS)
            if missing:
                generate_all_sounds(SOUNDS_DIR)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Failed to generate WAV sounds: %s", exc)

    def _ensure_worker_locked(self) -> None:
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

        with self._cond:
            self._ensure_worker_locked()
            if len(self._items) >= MAX_QUEUE_ITEMS:
                self._items.popleft()
            self._items.append(("wav", str(wav_path), ""))
            self._cond.notify()
        return True

    def speak(self, text: str, lang: str = "cmn", *, force: bool = False) -> bool:
        """Enqueue offline TTS speech piped through ALSA aplay (non-blocking).

        If more than MAX_PENDING_TTS speech items are already queued, drops the
        oldest TTS item so live commentary never falls behind.
        """
        cleaned = str(text or "").strip()
        if not cleaned:
            return False
        if not force and self.is_muted():
            return False

        with self._cond:
            self._ensure_worker_locked()
            tts_indices = [i for i, item in enumerate(self._items) if item[0] == "tts"]
            while len(tts_indices) >= MAX_PENDING_TTS:
                oldest_idx = tts_indices.pop(0)
                del self._items[oldest_idx]
                tts_indices = [i - 1 for i in tts_indices]
            if len(self._items) >= MAX_QUEUE_ITEMS:
                self._items.popleft()
            self._items.append(("tts", cleaned, lang))
            self._cond.notify()
        return True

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
            with self._cond:
                while not self._items:
                    self._cond.wait()
                kind, payload, extra = self._items.popleft()
            try:
                if kind == "wav":
                    self._play_wav_sync(payload)
                elif kind == "tts":
                    self._speak_sync(payload, extra)
            except Exception as exc:  # pragma: no cover - never kill worker thread
                logger.warning("Audio worker error (%s): %s", kind, exc)

    def _play_wav_sync(self, wav_path: str) -> None:
        aplay = shutil.which("aplay")
        if not aplay:
            print(f"[Audio][Local] play_sound -> {Path(wav_path).name}", flush=True)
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
        aplay = shutil.which("aplay")
        if not espeak or not aplay:
            print(f"[TTS][Local] {text}", flush=True)
            return

        device = _detect_alsa_device()
        espeak_cmd = [espeak, "-v", lang, "-s", "160", "--stdout", text]
        aplay_cmd = [aplay, "-q"]
        if device:
            aplay_cmd.extend(["-D", device])

        p_tts = subprocess.Popen(
            espeak_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        p_play = subprocess.Popen(
            aplay_cmd,
            stdin=p_tts.stdout,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if p_tts.stdout is not None:
            p_tts.stdout.close()
        try:
            p_play.wait(timeout=12)
            p_tts.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p_play.kill()
            p_tts.kill()


audio_player = AudioQueueWorker()
