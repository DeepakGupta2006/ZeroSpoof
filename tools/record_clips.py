#!/usr/bin/env python3
"""Record your own labelled test clips with the webcam, into the folder layout the dataset tools expect.

    python tools\\record_clips.py --out mydata --split train --label bonafide --count 20
    python tools\\record_clips.py --out mydata --split train --label replay   --count 20
    python tools\\record_clips.py --out mydata --split train --label photo    --count 20
    (then the same three with --split test and --count 10)

For every clip it waits for you to press Enter, counts down 3-2-1, records --seconds seconds, and saves
    mydata\\<split>\\bonafide\\clip_001.mp4        (label bonafide)
    mydata\\<split>\\attack\\replay\\clip_001.mp4   (label replay or photo = an attack)

What to do in front of the camera
  bonafide : you, live, looking at the camera. Vary light a little between clips (window, lamp), and vary distance.
  replay   : play a video of yourself on a PHONE or MONITOR and hold it in front of the webcam so the camera films the screen.
  photo    : hold a PRINTED photo of your face (or a photo on a phone screen) in front of the webcam.
Only record yourself, or people who agree to it. The clips are biometric data: keep them on your PC.

No preview window is shown (this works with the headless OpenCV the project uses). Check your framing first
with the Windows Camera app, close it, then run this. Use --camera 1 if camera 0 is not your webcam.
For testing without a camera, --camera can also be a video file path.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2

ATTACK_LABELS = {"replay", "photo"}


def beep() -> None:
    try:
        import winsound

        winsound.Beep(880, 150)
    except Exception:
        print("\a", end="", flush=True)


def open_camera(src: str):
    if src.isdigit():
        idx = int(src)
        cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW) if sys.platform == "win32" else cv2.VideoCapture(idx)
        if not cap.isOpened():
            cap = cv2.VideoCapture(idx)
    else:
        cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        sys.exit(f"could not open camera/source {src!r}. Close other apps that use the camera, or try --camera 1")
    return cap


def record_one(cap, path: Path, seconds: float, fps: float, size: tuple[int, int], looping: bool = False) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    if not vw.isOpened():
        sys.exit(f"could not write {path}")
    n, t0 = 0, time.time()
    while time.time() - t0 < seconds:
        ok, frame = cap.read()
        if not ok and looping:  # a video file used as a fake camera (testing): start again
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
        if not ok:
            break
        if (frame.shape[1], frame.shape[0]) != size:
            frame = cv2.resize(frame, size)
        vw.write(frame)
        n += 1
    vw.release()
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="dataset folder, e.g. mydata")
    ap.add_argument("--label", required=True, choices=["bonafide", "replay", "photo"])
    ap.add_argument("--split", default="train", choices=["train", "dev", "test"])
    ap.add_argument("--count", type=int, default=10, help="how many clips to record in this run")
    ap.add_argument("--seconds", type=float, default=12.0, help="length of each clip (10-15 s is good)")
    ap.add_argument("--camera", default="0", help="camera number (0, 1, ...) or a video file path for testing")
    ap.add_argument("--no-wait", action="store_true", help="do not wait for Enter between clips (for testing)")
    a = ap.parse_args()

    base = Path(a.out) / a.split / ("bonafide" if a.label == "bonafide" else f"attack/{a.label}")
    existing = sorted(base.glob("clip_*.mp4")) if base.exists() else []
    start = len(existing) + 1
    cap = open_camera(a.camera)
    for _ in range(5):  # let auto-exposure settle
        cap.read()
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 640), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 480)
    fps = cap.get(cv2.CAP_PROP_FPS)
    fps = fps if 5 <= fps <= 60 else 30.0
    print(f"camera {w}x{h} at about {fps:.0f} fps. Saving into {base}")
    print("Tip: what you film must match the label (" + a.label + "). Press Ctrl+C to stop at any time.\n")

    done = 0
    try:
        for i in range(start, start + a.count):
            if not a.no_wait:
                input(f"[{done + 1}/{a.count}] Get ready for a {a.label.upper()} clip, then press Enter...")
            for c in (3, 2, 1):
                print(f"  {c}...", flush=True)
                beep()
                time.sleep(1)
            print("  RECORDING", flush=True)
            path = base / f"clip_{i:03d}.mp4"
            n = record_one(cap, path, a.seconds, fps, (w, h), looping=not a.camera.isdigit())
            if n < fps * a.seconds * 0.5:
                print(f"  warning: only {n} frames were captured (camera slow or busy). Clip kept: {path.name}")
            else:
                print(f"  saved {path.name} ({n} frames)")
            done += 1
    except KeyboardInterrupt:
        print("\nstopped.")
    finally:
        cap.release()
    total = len(list(base.glob("clip_*.mp4")))
    print(f"\nDone. {total} {a.label} clips in {base}")


if __name__ == "__main__":
    main()
