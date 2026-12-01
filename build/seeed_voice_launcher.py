"""Run the unmodified Seeed voice_arm pipeline with the Team 40 adapter."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import runpy
import sys

import seeed_team40_adapter
import seeed_local_llm
import seeed_local_stt
import seeed_windows_tts

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SEEED = ROOT.parent / "seeed-lerobot-voice"


@contextmanager
def single_voice_instance():
    """Prevent stale voice windows from competing for the mic and COM5."""
    lock_path = ROOT / ".cache" / "seeed-voice.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    try:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError(
                    "Another Seeed voice listener is already running; close it before starting a new one."
                ) from exc
        else:  # pragma: no cover - Team 40 currently runs this launcher on Windows
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError(
                    "Another Seeed voice listener is already running; close it before starting a new one."
                ) from exc
        yield
    finally:
        handle.close()


def voice_dir(repo: Path) -> Path:
    path = repo.resolve() / "examples" / "voice_arm"
    required = {"pipeline.py", "wakeword.py", "audio_recorder.py", "stt.py", "llm.py", "tts.py"}
    if not path.is_dir() or not required.issubset({item.name for item in path.iterdir()}):
        raise RuntimeError(f"Unmodified Seeed voice_arm checkout not found at {path}")
    return path


def run_voice(repo: Path) -> None:
    path = voice_dir(repo)
    os.environ["LLM_MODEL"] = "offline-safe-rules"
    os.environ["STT_MODEL"] = "local-whisper.cpp"
    os.environ["TTS_VOICE"] = "Windows local"
    os.environ["ARM_PORT"] = "COM5 via Team40 adapter"
    os.environ["ARM_ID"] = "team40-approved"
    # Keep Seeed source untouched. Its pipeline imports `robot_arm`; inject the
    # Team 40 implementation only in memory for this process.
    sys.modules["robot_arm"] = seeed_team40_adapter
    sys.modules["stt"] = seeed_local_stt
    sys.modules["llm"] = seeed_local_llm
    if os.name == "nt":
        sys.modules["tts"] = seeed_windows_tts
    # Seeed's unmodified config requires this variable during import. Its Groq
    # clients are not imported because local STT/xAI/TTS modules are injected.
    os.environ.setdefault("GROQ_API_KEY", "unused-local-adapters")
    sys.path.insert(0, str(path))
    # This adapter imports Seeed's config module, so load it only after the
    # untouched voice_arm directory is on sys.path and its environment exists.
    import seeed_reliable_wakeword
    sys.modules["wakeword"] = seeed_reliable_wakeword
    runpy.run_path(str(path / "pipeline.py"), run_name="__main__")


def main() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeed-repo", type=Path, default=DEFAULT_SEEED)
    parser.add_argument("--check", action="store_true", help="Verify checkout and robot without motion")
    parser.add_argument("--action", choices=sorted(seeed_team40_adapter.SAFE_ACTIONS))
    parser.add_argument("--text", help="Run one typed command through the offline Seeed-compatible selector")
    parser.add_argument("--voice", action="store_true", help="Run Seeed wake-word voice pipeline")
    args = parser.parse_args()
    path = voice_dir(args.seeed_repo)
    print(f"[Launcher] Unmodified Seeed workflow: {path}")
    if args.check:
        arm = seeed_team40_adapter.get_arm()
        print(f"[Launcher] Team 40 ready: {arm.get_observation()}")
        return
    if args.action:
        arm = seeed_team40_adapter.get_arm()
        if not arm.send_action(args.action):
            raise SystemExit(1)
        print(f"[Launcher] Result: {arm.last_result}")
        return
    if args.text:
        selected = seeed_local_llm.chat(args.text)
        print(f"[Launcher] Selected: {selected}")
        if selected["action"] == "none":
            raise SystemExit("No safe action was selected.")
        arm = seeed_team40_adapter.get_arm()
        if not arm.send_action(selected["action"]):
            raise SystemExit(1)
        print(f"[Launcher] Result: {arm.last_result}")
        return
    if args.voice:
        with single_voice_instance():
            run_voice(args.seeed_repo)
        return
    parser.error("choose --check, --action, or --voice")


if __name__ == "__main__":
    main()
