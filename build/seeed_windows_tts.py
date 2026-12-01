"""Windows local speech adapter compatible with Seeed voice_arm/tts.py."""

from __future__ import annotations

import readiness


def speak(text: str) -> None:
    if not text:
        return
    print(f"[TTS/Windows local] Speaking: {text!r}")
    try:
        readiness.synthesize(text)
        print("[TTS/Windows] Done")
    except (OSError, RuntimeError) as exc:
        # Seeed executes the arm only after TTS returns. A missing Windows
        # voice must never prevent an otherwise valid and safe robot action.
        print(f"[TTS/Windows] Playback unavailable; continuing without speech: {exc}")
