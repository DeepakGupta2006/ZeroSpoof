"""Challenge-response liveness.

The server picks a random challenge (turn head left/right, or blink twice) at session creation and
sends it to the browser. A pre-recorded replay, a printed photo or a looped virtual-camera clip
cannot react to a challenge it has never seen. A *live* face-swap attacker can, so this module is
only one signal; rPPG and artifact checks cover that case.

Convention: the browser reports `yaw` in degrees, negative = user turned to their LEFT.
It reports `blink` as a 0..1 eye-closure score (MediaPipe eyeBlink blendshape average).
"""
from __future__ import annotations

import secrets
from typing import Any

import numpy as np

from . import ModuleResult, unavailable

CHALLENGES = ["turn_left", "turn_right", "blink_twice"]
YAW_REQUIRED_DEG = 14.0


def new_challenge(mode: str = "single") -> dict[str, Any]:
    """mode "single": one random move. mode "sequence": all three moves in a random order, each judged in its
    own time window (a recording cannot know the order in advance)."""
    if mode == "sequence":
        steps = list(CHALLENGES)
        secrets.SystemRandom().shuffle(steps)
        return {"type": "sequence", "steps": steps, "nonce": secrets.token_hex(8)}
    return {"type": secrets.choice(CHALLENGES), "nonce": secrets.token_hex(8)}


def _blink_count(blink: np.ndarray, thr: float = 0.5) -> int:
    """Blinks in a window, judged against the person's own open-eye level (soft blinks, glasses and low light
    give smaller peaks than the 0.5 a fixed threshold would need). Hysteresis stops one slow blink counting twice."""
    if len(blink) < 3:
        return 0
    base = float(np.median(blink))  # eyes are open most of the time
    hi = max(0.28, base + 0.25)
    lo = base + 0.12
    n, closed = 0, False
    for v in blink:
        if not closed and v >= hi:
            closed, n = True, n + 1
        elif closed and v <= lo:
            closed = False
    return n


def _check_step(kind: str, t_ms: np.ndarray, yaw: np.ndarray, blink: np.ndarray, window: tuple[float, float]) -> tuple[bool, dict[str, Any]]:
    """Judge ONE move inside its window. Returns (passed, details)."""
    start, end = window
    m = (t_ms >= start) & (t_ms <= end)
    details: dict[str, Any] = {"type": kind}
    if m.sum() < 15:
        details["reason"] = "no video during this step"
        return False, details
    y, b = yaw[m], blink[m]
    if kind in ("turn_left", "turn_right"):
        sign = -1.0 if kind == "turn_left" else 1.0
        # Measured from where the head was when this move started: in a sequence the head may still be coming back
        # from the previous move, and that old position must not count as turning the wrong way.
        y = y - float(np.median(y[:3]))
        reached = float(np.max(sign * y))
        opposite = float(np.max(-sign * y))
        details.update({"max_yaw_in_direction": round(reached, 1), "max_yaw_opposite": round(opposite, 1)})
        return reached >= YAW_REQUIRED_DEG and reached > opposite + 4.0, details
    n = _blink_count(b)
    details["blinks"] = n
    return n >= 2, details


def evaluate(challenge: dict[str, Any] | None, t_ms: np.ndarray, yaw: np.ndarray, blink: np.ndarray,
             window: tuple[float, float] | None, steps: list[tuple[float, float]] | None = None) -> ModuleResult:
    """window = (start_ms, end_ms) in client time, reported by the client when the challenge ran.
    steps = one (start_ms, end_ms) per move for a "sequence" challenge."""
    name = "challenge"
    if not challenge:
        return unavailable(name, "no challenge issued")
    if window is None:
        return unavailable(name, "challenge not performed yet")

    if challenge["type"] == "sequence":
        order = challenge.get("steps", [])
        if not steps or len(steps) != len(order):
            return unavailable(name, "sequence steps were not reported")
        results = [_check_step(k, t_ms, yaw, blink, w) for k, w in zip(order, steps)]
        passed = sum(1 for ok, _ in results if ok)
        total = len(order)
        details = {"type": "sequence", "passed": passed, "total": total,
                   "steps": [{**d, "passed": ok} for ok, d in results]}
        # All moves done = 1.0. One missed move = suspicious (review). Two or more missed = strong evidence (fail).
        score = 1.0 if passed == total else 0.25 * passed / total
        res = ModuleResult(name, score=score, confidence=0.85, details=details)
        if passed < total:
            missed = ", ".join(k for k, (ok, _) in zip(order, results) if not ok)
            res.flag("challenge_failed", "high", f"User did not perform {total - passed} of {total} random moves ({missed}).")
        return res

    ok, details = _check_step(challenge["type"], t_ms, yaw, blink, window)
    if details.get("reason"):
        return ModuleResult(name, score=0.0, confidence=0.7, details=details)
    res = ModuleResult(name, score=1.0 if ok else 0.0, confidence=0.8, details=details)
    if not ok:
        res.flag("challenge_failed", "high", f"User did not perform the random challenge ({challenge['type']}).")
    return res
