"""Loopback-only English voice interface for guarded direct SO-101 control."""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import secrets
import threading

import direct_control
import readiness
from voice_toggle import Recorder

ROOT = readiness.ROOT
VOICE_PROMPT = (
    "SO-101 robot command. Motor one positive five degrees. "
    "Motor three negative two degrees. Gripper open to fifty percent. "
    "Vocabulary: motor, gripper, positive, negative, degrees, percent."
)


class Console:
    def __init__(self, live: bool):
        self.live = live
        self.lock = threading.RLock()
        self.recorder = Recorder(20)
        self.recording = False
        self.busy = False
        self.execute_after_recording = False
        self.events = []
        self.serial = 0
        self.add("system", "Ready in LIVE mode." if live else "Ready in preview-only mode. Motors are locked.")

    def add(self, kind, text):
        with self.lock:
            self.serial += 1
            self.events.append({"id": self.serial, "kind": kind, "text": text})
            self.events = self.events[-300:]

    def state(self):
        with self.lock:
            return {"live": self.live, "busy": self.busy, "recording": self.recording,
                    "events": list(self.events)}

    def process(self, text: str, execute: bool):
        if not isinstance(text, str) or not text.strip() or len(text) > 300:
            raise ValueError("Enter one short English command.")
        with self.lock:
            if self.busy:
                raise ValueError("Another operation is active.")
            self.busy = True
            self.add("you", text + (" [execute]" if execute else " [preview]"))
        threading.Thread(target=self._process, args=(text, execute), daemon=True).start()

    def _process(self, text, execute):
        try:
            action = direct_control.parse_command(text)
            self.add("result", json.dumps({"status": "parsed", "action": action,
                                            "motion_sent": False}, indent=2))
            if execute:
                if not self.live:
                    raise ValueError("Execution is locked. Restart the server with --live after supervised readiness checks.")
                self.add("system", "Calibration verified. Executing guarded movement…")
                self.add("result", json.dumps(direct_control.execute(action), indent=2))
        except Exception as exc:
            self.add("error", str(exc) if isinstance(exc, (ValueError, RuntimeError, OSError)) else type(exc).__name__)
        finally:
            with self.lock:
                self.busy = False

    def start_recording(self, execute=False):
        with self.lock:
            if self.busy or self.recording:
                raise ValueError("Another operation is active.")
            self.recorder.start()
            self.recording = True
            self.execute_after_recording = bool(execute)
            self.add("system", "Recording. Speak one English command, then click Finish.")

    def finish_recording(self):
        with self.lock:
            if not self.recording:
                raise ValueError("Microphone is not recording.")
            audio = self.recorder.stop()
            execute = self.execute_after_recording
            self.recording = False
            self.busy = True
        threading.Thread(target=self._transcribe, args=(audio, execute), daemon=True).start()

    def _transcribe(self, audio, execute):
        try:
            self.add("system", "Microphone off. Transcribing locally…")
            text = readiness.transcribe(audio, prompt=VOICE_PROMPT)["text"]
            self.add("transcript", text)
            action = direct_control.parse_command(text)
            self.add("result", json.dumps({"status": "parsed", "action": action,
                                            "motion_sent": False}, indent=2))
            if execute:
                if not self.live:
                    raise ValueError("Execution is locked. Voice command was previewed only.")
                self.add("result", json.dumps(direct_control.execute(action), indent=2))
        except Exception as exc:
            self.add("error", str(exc) if isinstance(exc, (ValueError, RuntimeError, OSError)) else type(exc).__name__)
        finally:
            with self.lock:
                self.busy = False

    def read(self):
        with self.lock:
            if self.busy:
                raise ValueError("Another operation is active.")
            self.busy = True
        def worker():
            try:
                self.add("result", json.dumps(direct_control.read_state(), indent=2))
            except Exception as exc:
                self.add("error", str(exc))
            finally:
                with self.lock:
                    self.busy = False
        threading.Thread(target=worker, daemon=True).start()

    def release(self):
        if not self.live:
            raise ValueError("Preview mode has not enabled torque.")
        with self.lock:
            if self.busy:
                raise ValueError("Another operation is active.")
            self.busy = True
        def worker():
            try:
                self.add("result", json.dumps(direct_control.release_torque(), indent=2))
            except Exception as exc:
                self.add("error", str(exc))
            finally:
                with self.lock:
                    self.busy = False
        threading.Thread(target=worker, daemon=True).start()


def serve(port: int, live: bool):
    console, token = Console(live), secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, code, value, content_type="application/json"):
            data = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            expected = f"127.0.0.1:{self.server.server_port}"
            return self.headers.get("Host") == expected and secrets.compare_digest(
                self.headers.get("X-Control-Token", ""), token)

        def do_GET(self):
            if self.path == "/api/state":
                self.reply(200, console.state()) if self.authorized() else self.reply(403, {"error": "Access denied."})
                return
            files = {"/": ("index.html", "text/html; charset=utf-8"),
                     "/app.js": ("app.js", "text/javascript"),
                     "/style.css": ("style.css", "text/css")}
            if self.path not in files:
                self.reply(404, {"error": "Not found."})
                return
            name, mime = files[self.path]
            self.reply(200, (ROOT / "build/direct_voice_ui" / name).read_bytes(), mime)

        def do_POST(self):
            if not self.authorized():
                self.reply(403, {"error": "Access denied."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 4096:
                    raise ValueError("Invalid request size.")
                body = json.loads(self.rfile.read(length))
                if self.path == "/api/command":
                    console.process(body.get("text", ""), bool(body.get("execute", False)))
                elif self.path == "/api/record":
                    console.start_recording(bool(body.get("execute", False)))
                elif self.path == "/api/finish":
                    console.finish_recording()
                elif self.path == "/api/read":
                    console.read()
                elif self.path == "/api/release":
                    console.release()
                else:
                    raise ValueError("Unknown action.")
                self.reply(200, {"ok": True})
            except (ValueError, RuntimeError, OSError, TypeError) as exc:
                self.reply(400, {"error": str(exc)})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"SO101 direct voice: http://127.0.0.1:{server.server_port}/#{token}", flush=True)
    print("LIVE execution enabled." if live else "Preview-only: motor execution is locked.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        console.recorder.cancel()
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8871)
    parser.add_argument("--live", action="store_true", help="Allow guarded motor writes")
    args = parser.parse_args()
    serve(args.port, args.live)
