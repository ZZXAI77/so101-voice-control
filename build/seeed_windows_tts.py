"""Windows local speech adapter compatible with Seeed voice_arm/tts.py."""

from __future__ import annotations

import readiness


def speak(text: str) -> None:
    if not text:
        return
    print(f"[TTS/Windows local] Speaking: {text!r}")
    readiness.synthesize(text)
    print("[TTS/Windows] Done")
