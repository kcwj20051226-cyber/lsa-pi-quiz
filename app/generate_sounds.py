"""Generate lightweight, pleasant offline WAV sound effects using Python stdlib."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

SOUNDS_DIR = Path(__file__).resolve().parent / "sounds"
SAMPLE_RATE = 22050


def _write_wav(path: Path, samples: list[float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # 16-bit PCM
        wf.setframerate(SAMPLE_RATE)
        frames = bytearray()
        for s in samples:
            clamped = max(-1.0, min(1.0, s))
            frames.extend(struct.pack("<h", int(clamped * 32767)))
        wf.writeframes(bytes(frames))


def _tone(freq: float, duration: float, volume: float = 0.45, decay: float = 4.0) -> list[float]:
    n = int(SAMPLE_RATE * duration)
    attack = max(1, int(SAMPLE_RATE * 0.008))
    out: list[float] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        env = math.exp(-decay * t)
        if i < attack:
            env *= i / attack
        # Fundamental + gentle 2nd harmonic for warm chime tone
        val = 0.8 * math.sin(2.0 * math.pi * freq * t) + 0.2 * math.sin(4.0 * math.pi * freq * t)
        out.append(volume * env * val)
    return out


def _chord(freqs: list[float], duration: float, volume: float = 0.4, decay: float = 2.5) -> list[float]:
    n = int(SAMPLE_RATE * duration)
    attack = max(1, int(SAMPLE_RATE * 0.01))
    out: list[float] = []
    scale = volume / max(1, len(freqs))
    for i in range(n):
        t = i / SAMPLE_RATE
        env = math.exp(-decay * t)
        if i < attack:
            env *= i / attack
        val = sum(math.sin(2.0 * math.pi * f * t) for f in freqs)
        out.append(scale * env * val)
    return out


def generate_all_sounds(target_dir: Path = SOUNDS_DIR) -> dict[str, Path]:
    """Generate correct, wrong, tick, and finish WAV files."""
    target_dir.mkdir(parents=True, exist_ok=True)

    # 1. correct.wav: bright ascending triad (C5 -> E5 -> G5 -> C6)
    correct_samples = (
        _tone(523.25, 0.09, 0.45, 5.0)
        + _tone(659.25, 0.09, 0.45, 5.0)
        + _tone(783.99, 0.09, 0.45, 5.0)
        + _tone(1046.50, 0.24, 0.50, 4.5)
    )
    correct_path = target_dir / "correct.wav"
    _write_wav(correct_path, correct_samples)

    # 2. wrong.wav: soft low descending two-tone (E3 -> C3)
    wrong_samples = _tone(220.0, 0.14, 0.45, 4.0) + _tone(164.81, 0.28, 0.45, 3.5)
    wrong_path = target_dir / "wrong.wav"
    _write_wav(wrong_path, wrong_samples)

    # 3. tick.wav: crisp short countdown/start click (980Hz, 55ms)
    tick_samples = _tone(980.0, 0.055, 0.42, 28.0)
    tick_path = target_dir / "tick.wav"
    _write_wav(tick_path, tick_samples)

    # 4. lock.wav: neutral soft pop when a player locks in an answer (no spoiler)
    lock_samples = _tone(660.0, 0.065, 0.38, 22.0)
    lock_path = target_dir / "lock.wav"
    _write_wav(lock_path, lock_samples)

    # 5. finish.wav: cheerful victory fanfare
    finish_samples = (
        _tone(523.25, 0.11, 0.45, 4.0)
        + _tone(659.25, 0.11, 0.45, 4.0)
        + _tone(783.99, 0.11, 0.45, 4.0)
        + _chord([523.25, 659.25, 783.99, 1046.50], 0.55, 0.55, 2.2)
    )
    finish_path = target_dir / "finish.wav"
    _write_wav(finish_path, finish_samples)

    return {
        "correct": correct_path,
        "wrong": wrong_path,
        "tick": tick_path,
        "lock": lock_path,
        "finish": finish_path,
    }


if __name__ == "__main__":
    files = generate_all_sounds()
    for name, p in files.items():
        print(f"Generated {name}: {p} ({p.stat().st_size} bytes)")
