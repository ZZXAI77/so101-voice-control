"""Race-free wake-word detector for the unmodified Seeed pipeline on Windows."""

from __future__ import annotations

import threading
import time

import numpy as np
import pyaudio
from openwakeword.model import Model

import config


class WakeWordDetector:
    """Use a lock so pause cannot close a stream while the reader uses it."""

    def __init__(self):
        self._p = pyaudio.PyAudio()
        self._model = Model(
            wakeword_models=[config.WAKEWORD_MODEL], vad_threshold=0.5
        )
        self._chunk_size = int(config.SAMPLE_RATE * 0.08)
        self._stream = None
        self._stream_lock = threading.Lock()
        self._running = False
        self._enabled = threading.Event()
        self._thread = None
        self.on_detected = None
        self._last_trigger = 0.0

    def _open_stream_locked(self):
        self._stream = self._p.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=config.SAMPLE_RATE,
            input=True,
            input_device_index=config.MIC_INDEX,
            frames_per_buffer=self._chunk_size,
        )

    def _close_stream_locked(self):
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop_stream()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def start(self):
        self._running = True
        with self._stream_lock:
            self._open_stream_locked()
        self._enabled.set()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        print(f"[WakeWord] Listening for '{config.WAKEWORD_MODEL}' ...")

    def pause(self):
        self._enabled.clear()
        with self._stream_lock:
            self._close_stream_locked()
        print("[WakeWord] Paused — mic released")

    def resume(self):
        self._model.reset()
        with self._stream_lock:
            self._close_stream_locked()
            self._open_stream_locked()
        self._enabled.set()
        print(f"[WakeWord] Resumed — listening for '{config.WAKEWORD_MODEL}' ...")

    def stop(self):
        self._running = False
        self._enabled.set()
        with self._stream_lock:
            self._close_stream_locked()
        if self._thread:
            self._thread.join(timeout=3)
        self._p.terminate()
        print("[WakeWord] Stopped")

    def _loop(self):
        while self._running:
            self._enabled.wait()
            if not self._running:
                break
            try:
                with self._stream_lock:
                    if not self._enabled.is_set() or self._stream is None:
                        continue
                    raw = self._stream.read(
                        self._chunk_size, exception_on_overflow=False
                    )
            except Exception as exc:
                if self._enabled.is_set() and self._running:
                    print(f"[WakeWord] Stream read error: {exc}")
                    time.sleep(0.1)
                continue

            predictions = self._model.predict(np.frombuffer(raw, dtype=np.int16))
            confidence = predictions.get(config.WAKEWORD_MODEL, 0.0)
            now = time.time()
            if (
                confidence > config.WAKEWORD_THRESHOLD
                and now - self._last_trigger > config.WAKEWORD_COOLDOWN
            ):
                self._last_trigger = now
                print(f"[WakeWord] Detected! confidence={confidence:.2f}")
                if self.on_detected:
                    self.on_detected(confidence)
