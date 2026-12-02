"""LiveSession: buffers a stream, runs every detector, and fuses the result."""
from __future__ import annotations

import base64
import hashlib
import math
import time
from math import gcd
from typing import Any

import numpy as np
from scipy import signal

from . import fusion
from .config import settings
from .detectors import ModuleResult, unavailable, audio, challenge, depth, fingerprint, moire, rppg

MAX_SECONDS = 40
MAX_FRAMES = int(MAX_SECONDS * 65)
MAX_PATCHES = 400
MAX_ROIS = 6
PATCH = moire.PATCH
AUDIO_SR = audio.SR


class ProtocolError(ValueError):
    pass


def _num(v: Any, what: str) -> float:
    """A finite number, or ProtocolError. Rejects NaN/Infinity (valid in Python's JSON parser, poison for the maths),
    booleans and strings."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ProtocolError(f"{what} must be a finite number")
    return float(v)


def _list(v: Any, what: str) -> list:
    if v is None:
        return []
    if not isinstance(v, list):
        raise ProtocolError(f"{what} must be a list")
    return v


MIN_FRAMES_FOR_REPLAY_CHECK = 30


class LiveSession:
    def __init__(self, sid: str, key_id: str, chall: dict[str, Any] | None, offline: bool = False) -> None:
        self.offline = offline  
        self.sid, self.key_id, self.challenge = sid, key_id, chall
        self.t: list[float] = []
        self.rois: list[list[list[float]]] = []
        self.yaw: list[float] = []
        self.blink: list[float] = []
        self.patch_t: list[float] = []
        self.patches: list[np.ndarray] = []
        self.audio_chunks: list[np.ndarray] = []
        self.audio_samples = 0
        self.fingerprint: dict[str, Any] = {}
        self.face_tracker = True 
        self.challenge_window: tuple[float, float] | None = None
        self.challenge_steps: list[tuple[float, float]] | None = None
        self.k_rois: int | None = None
        self.latencies: list[float] = []
        self.replayed = False  # set by the server when this exact sensor recording was already submitted
        self.started = time.time()

    def add_hello(self, msg: dict[str, Any]) -> None:
        fp = msg.get("fingerprint")
        if isinstance(fp, dict):
            self.fingerprint = fp
        self.face_tracker = msg.get("faceTracker", True) is not False

    def add_video(self, msg: dict[str, Any]) -> None:
        for fr in _list(msg.get("frames"), "frames")[:200]:
            if len(self.t) >= MAX_FRAMES:
                raise ProtocolError("too many frames")
            if not isinstance(fr, dict):
                raise ProtocolError("bad frame")
            try:
                t = _num(fr["t"], "t")
                rois = np.asarray(fr["rois"], dtype=np.float64)
            except (KeyError, TypeError, ValueError):
                raise ProtocolError("bad frame")
            if rois.ndim != 2 or rois.shape[1] != 3 or not (1 <= rois.shape[0] <= MAX_ROIS) or not np.isfinite(rois).all():
                raise ProtocolError("bad rois")
            yaw = _num(fr.get("yaw", 0.0), "yaw")
            blink = _num(fr.get("blink", 0.0), "blink")
            if self.k_rois is None:
                self.k_rois = rois.shape[0]
            if rois.shape[0] != self.k_rois or (self.t and t <= self.t[-1]):
                continue
            self.t.append(t)
            self.rois.append(np.clip(rois, 0, 255).tolist())
            self.yaw.append(yaw)
            self.blink.append(blink)
        for p in _list(msg.get("patches"), "patches")[:20]:
            if len(self.patches) >= MAX_PATCHES:
                break
            try:
                raw = base64.b64decode(p["data"], validate=True)
                if len(raw) != PATCH * PATCH:
                    raise ValueError
                pt = _num(p.get("t", 0.0), "t")
            except ProtocolError:
                raise
            except Exception:
                raise ProtocolError("bad patch")
            self.patches.append(np.frombuffer(raw, dtype=np.uint8).reshape(PATCH, PATCH).copy())
            self.patch_t.append(pt)

    def add_audio(self, msg: dict[str, Any]) -> None:
        sr = _num(msg.get("sr", AUDIO_SR), "sr")
        if sr != int(sr) or not (8000 <= sr <= 48000):
            raise ProtocolError("bad sample rate")
        sr = int(sr)
        try:
            pcm = np.frombuffer(base64.b64decode(msg["pcm"], validate=True), dtype="<i2").astype(np.float32) / 32768.0
        except Exception:
            raise ProtocolError("bad audio")
        if sr != AUDIO_SR:
            g = gcd(sr, AUDIO_SR)
            pcm = signal.resample_poly(pcm, AUDIO_SR // g, sr // g).astype(np.float32)
        if self.audio_samples + len(pcm) > MAX_SECONDS * AUDIO_SR:
            raise ProtocolError("too much audio")
        self.audio_chunks.append(pcm)
        self.audio_samples += len(pcm)

    def set_challenge_window(self, msg: dict[str, Any]) -> None:
        if not self.challenge or msg.get("nonce") != self.challenge["nonce"]:
            raise ProtocolError("challenge nonce mismatch")
        window = (_num(msg.get("start"), "start"), _num(msg.get("end"), "end"))
        if self.challenge["type"] == "sequence":
            order = self.challenge.get("steps", [])
            raw = _list(msg.get("steps"), "steps")
            if len(raw) != len(order):
                raise ProtocolError("wrong number of challenge steps")
            steps = []
            for want, st in zip(order, raw):
                if not isinstance(st, dict) or st.get("type") != want:
                    raise ProtocolError("challenge steps are not in the issued order")
                a, b = _num(st.get("start"), "start"), _num(st.get("end"), "end")
                if b <= a or (steps and a < steps[-1][1] - 1.0):
                    raise ProtocolError("bad challenge step times")
                steps.append((a, b))
            self.challenge_steps = steps
            window = (steps[0][0], steps[-1][1])
        self.challenge_window = window  # only stored once everything above was accepted

    def telemetry_digest(self) -> str | None:
        """Fingerprint of the raw sensor recording (timestamps, colour samples, pose, patches).

        A real camera never produces the same recording twice, so the same digest arriving in two different
        sessions means somebody recorded a genuine session's stream and is replaying it. None if the session is
        too short for the comparison to mean anything."""
        if len(self.t) < MIN_FRAMES_FOR_REPLAY_CHECK:
            return None
        h = hashlib.sha256()
        for arr in (np.asarray(self.t), np.asarray(self.rois), np.asarray(self.yaw), np.asarray(self.blink)):
            h.update(np.ascontiguousarray(arr, dtype=np.float64).tobytes())
        for p in self.patches:
            h.update(p.tobytes())
        return h.hexdigest()

    @property
    def elapsed(self) -> float:
        return (self.t[-1] - self.t[0]) / 1000.0 if len(self.t) > 1 else 0.0

    def analyze(self, final: bool = False) -> dict[str, Any]:
        t0 = time.perf_counter()
        t = np.asarray(self.t)
        rois = np.asarray(self.rois) if self.rois else np.zeros((0, 1, 3))
        yaw, blink = np.asarray(self.yaw), np.asarray(self.blink)
        mods: dict[str, ModuleResult] = {}

        if len(t) > 1:
            mods["rppg"] = rppg.analyze(t, rois, min_seconds=settings.min_seconds, yaw=yaw, skip_window=self.challenge_window)
            mods["stream"] = fingerprint.stream_checks(t, rois, self.patches, check_timing=not self.offline)
            if self.face_tracker:
                mods["challenge"] = challenge.evaluate(self.challenge, t, yaw, blink, self.challenge_window, self.challenge_steps)
            else: 
                mods["challenge"] = unavailable("challenge", "face tracking unavailable in this browser")
        if final and self.challenge and self.face_tracker and self.challenge_window is None and "challenge" in mods:
            # A challenge was issued but the client never reported performing it (or the report was invalid). Without
            # this rule an attacker with a convincing pulse could simply skip the challenge. Suspicious -> review.
            ch = ModuleResult("challenge", score=0.2, confidence=0.8, details={"reason": "challenge was issued but not reported"})
            ch.flag("challenge_skipped", "medium", "The liveness challenge was issued but no valid result was reported.")
            mods["challenge"] = ch
        mods["moire"] = moire.analyze(self.patches)
        mods["depth"] = depth.analyze(self.patches)
        mods["audio"] = audio.analyze(np.concatenate(self.audio_chunks) if self.audio_chunks else None)
        mods["fingerprint"] = fingerprint.client_checks(self.fingerprint)

        if self.replayed:
            st = mods.get("stream") or ModuleResult("stream")
            st.score, st.confidence = 0.0, 1.0
            st.details["reason"] = "identical sensor data was already submitted in another session"
            st.flag("replayed_telemetry", "high", "This exact sensor recording was already submitted: replayed session")
            mods["stream"] = st

        verdict = fusion.decide(mods, self.elapsed, final)
        if not self.face_tracker and verdict.verdict == "pass":
           
            verdict.verdict = "review"
            verdict.reasons.append("challenge could not be performed (face tracking unavailable): manual review")
        latency = (time.perf_counter() - t0) * 1000.0
        self.latencies.append(latency)

        flags: list[dict[str, str]] = []
        for m in mods.values():
            flags.extend(m.flags)
        order = {"high": 0, "medium": 1, "low": 2, "info": 3}
        flags.sort(key=lambda f: order.get(f["severity"], 9))

        return {
            "verdict": verdict.verdict,
            "probability": round(verdict.probability, 4),
            "reasons": verdict.reasons,
            "elapsed_s": round(self.elapsed, 1),
            "modules": {n: m.to_dict() for n, m in mods.items()},
            "flags": flags,
            "latency_ms": {"last": round(latency, 1), "p50": round(float(np.median(self.latencies)), 1)},
        }
