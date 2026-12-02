#!/usr/bin/env python3
"""ZeroSpoof self-check: tells you in plain words why a run might fail or end in "review".

    cd ZeroSpoof
    python tools/doctor.py            # run with the backend venv active

Checks: Python version, required packages, OpenCV version (offline tools), whether the backend (:8000) and
web app (:3000) are answering, whether the face-model download is reachable, and the demo switch.
"""
from __future__ import annotations

import importlib
import json
import os
import socket
import sys
import urllib.request

OK, WARN, BAD = "[ OK ]", "[WARN]", "[FAIL]"
bad = 0


def say(tag: str, msg: str) -> None:
    global bad
    bad += tag == BAD
    print(f"{tag} {msg}")


def pkg(name: str, pip: str | None = None, required: bool = True) -> None:
    try:
        m = importlib.import_module(name)
        say(OK, f"{name} {getattr(m, '__version__', '')}".strip())
    except Exception:
        say(BAD if required else WARN, f"{name} missing: pip install {pip or name}")


def http(url: str, timeout: float = 4.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read(2000)
    except Exception as e:  # noqa: BLE001
        return None, str(e).encode()


def main() -> int:
    v = sys.version_info
    say(OK if v >= (3, 10) else BAD, f"Python {v.major}.{v.minor}.{v.micro} (need 3.10+)")
    for n, p in [("fastapi", None), ("uvicorn", None), ("numpy", None), ("scipy", None), ("sqlalchemy", "'sqlalchemy<2.1'"), ("websockets", None), ("httpx", None)]:
        pkg(n, p)
    try:
        import cv2

        major = int(cv2.__version__.split(".")[0])
        say(OK if major == 4 else WARN, f"opencv {cv2.__version__}" + ("" if major == 4 else "  -> offline dataset tools need: pip install \"opencv-python-headless>=4.9,<5\""))
    except Exception:
        say(WARN, "opencv not installed (only needed for tools/video_to_session.py and dataset scoring)")

    st, body = http("http://localhost:8000/health")
    if st == 200:
        info = json.loads(body or b"{}")
        say(OK, f"backend answering on :8000 {info}")
    else:
        say(BAD, "backend not answering on :8000. Start it: cd inference; .\\.venv\\Scripts\\Activate.ps1; uvicorn zerospoof.main:app --port 8000")
    st, _ = http("http://localhost:3000")
    say(OK if st else BAD, "web app answering on :3000" if st else "web app not answering on :3000. Start it: cd web; npm run dev")

    # The browser downloads the face model from here. If it cannot, the challenge is unavailable and the result is "review".
    url = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=6) as r:
            say(OK, f"face model download reachable (HTTP {r.status})")
    except Exception as e:  # noqa: BLE001
        say(WARN, f"face model download not reachable from this PC ({type(e).__name__}). Without it the head-turn check cannot run, so results end in 'review'")

    models = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "inference", "models")
    for f, what, fix in [("depth.onnx", "depth (flat photo/screen) check", "pip install onnxruntime; python tools/get_models.py"),
                         ("audio.onnx", "deep voice-clone model (optional)", "see docs/MODELS.md")]:
        if os.path.exists(os.path.join(models, f)):
            say(OK, f"{f} present ({what})")
        else:
            note = "shows n/a" if f == "depth.onnx" else "the simple built-in audio check is used instead (audio shows n/a only when the microphone is silent or blocked)"
            say(WARN, f"{f} not installed: the {what} {note}. Fix: {fix}")

    if os.environ.get("ZS_DEMO_RELAX") == "1":
        say(WARN, "ZS_DEMO_RELAX=1 is set in THIS terminal (demo only: ignores an inconclusive pulse)")
    else:
        say(OK, "ZS_DEMO_RELAX not set here. Webcam pulse is often weak; for demos set it in the BACKEND terminal: $env:ZS_DEMO_RELAX=\"1\"")
    try:
        socket.create_connection(("localhost", 8080), timeout=1).close()
        say(OK, "Go gateway answering on :8080 (optional)")
    except OSError:
        say(OK, "Go gateway not running (optional; the demo does not need it)")

    print("\nAll required checks passed." if not bad else f"\n{bad} problem(s) found. Fix the [FAIL] lines first.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
