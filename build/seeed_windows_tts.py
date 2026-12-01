"""Windows playback adapter for Seeed's Groq Orpheus TTS response."""

from __future__ import annotations

from pathlib import Path
import tempfile
import winsound


def speak(text: str) -> None:
    if not text:
        return
    import config
    from groq import Groq

    print(f"[TTS/Windows] Speaking: {text!r}")
    client = Groq(api_key=config.GROQ_API_KEY)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
        path = Path(handle.name)
    try:
        response = client.audio.speech.create(
            model=config.TTS_MODEL,
            voice=config.TTS_VOICE,
            response_format="wav",
            input=text,
        )
        response.write_to_file(path)
        winsound.PlaySound(str(path), winsound.SND_FILENAME)
    finally:
        path.unlink(missing_ok=True)
    print("[TTS/Windows] Done")
