"""Use the project's local whisper.cpp with Seeed's in-memory WAV interface."""

from __future__ import annotations

from pathlib import Path
import tempfile

import readiness

PROMPT = "Turn around. Open the gripper. Close the gripper. Set the gripper halfway."


def transcribe(wav_bytes: bytes) -> str:
    cache = readiness.ROOT / ".cache" / "seeed-voice"
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".wav", dir=cache, delete=False) as handle:
        path = Path(handle.name)
        handle.write(wav_bytes)
    try:
        result = readiness.transcribe(path, prompt=PROMPT)
        print(f"[STT/Local] Heard: {result['text']!r} in {result['elapsed_seconds']}s")
        return result["text"]
    finally:
        path.unlink(missing_ok=True)
