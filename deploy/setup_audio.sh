#!/usr/bin/env bash
# Force Raspberry Pi 3B audio output to 3.5mm analog headphone jack and set volume.
# Safe to run both as root (install/boot) and as quizapp (ExecStartPre).

set -u

if ! command -v amixer >/dev/null 2>&1; then
  echo "amixer not installed; skipping audio routing."
  exit 0
fi

# 1. Legacy bcm2835 routing: 1 = 3.5mm analog jack, 2 = HDMI
amixer cset numid=3 1 >/dev/null 2>&1 || true

# 2. Modern Raspberry Pi OS (Bullseye/Bookworm) exposes separate "Headphones" ALSA card
if grep -q "Headphones" /proc/asound/cards 2>/dev/null; then
  amixer -c Headphones sset Headphone 88% unmute >/dev/null 2>&1 || true
  amixer -c Headphones sset PCM 88% unmute >/dev/null 2>&1 || true
else
  amixer sset PCM 88% unmute >/dev/null 2>&1 || true
  amixer sset Master 88% unmute >/dev/null 2>&1 || true
fi

# 3. Persist ALSA mixer settings across reboots if running as root
if [[ ${EUID:-1} -eq 0 ]] && command -v alsactl >/dev/null 2>&1; then
  alsactl store >/dev/null 2>&1 || true
fi

exit 0
