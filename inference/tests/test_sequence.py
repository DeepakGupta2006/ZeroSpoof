"""Guided challenge: blink + turn left + turn right, in a random order, each judged in its own window."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from zerospoof import fusion, synth
from zerospoof.detectors import challenge as challenge_mod
from zerospoof.main import app
from zerospoof.simclient import session_messages

from .test_api import KEY


@pytest.fixture(scope="module")
def client():
    # the test sends a 25 s recording as fast as it can; a real browser sends a few messages per second
    from zerospoof.config import settings

    old = settings.ws_max_msgs_per_s
    settings.ws_max_msgs_per_s = 10_000
    try:
        with TestClient(app) as c:
            yield c
    finally:
        settings.ws_max_msgs_per_s = old


def run_seq(client, kind, seed, skip=None, mutate=None):
    """skip = set of move NAMES the genuine person does not perform (the order is random, so positions are not stable)"""
    r = client.post("/v1/sessions", json={"external_id": f"seq-{kind}", "challenge_mode": "sequence"}, headers=KEY)
    assert r.status_code == 201, r.text
    created = r.json()
    ch = created["challenge"]
    assert ch["type"] == "sequence" and sorted(ch["steps"]) == sorted(challenge_mod.CHALLENGES)
    s = synth.generate(kind, seed=seed, challenge="sequence", steps=ch["steps"], skip_steps={i for i, k in enumerate(ch["steps"]) if k in (skip or ())})
    msgs = session_messages(s, ch["nonce"])
    if mutate:
        msgs = mutate(msgs)
    with client.websocket_connect(f"/ws?token={created['client_token']}") as ws:
        seen_error = None
        for m in msgs:
            ws.send_text(json.dumps(m))
            if m["type"] == "hello":
                assert ws.receive_json()["type"] == "ready"
        while True:
            msg = ws.receive_json()
            if msg["type"] == "error":
                seen_error = msg
                continue
            if msg["type"] == "final":
                return created, msg, seen_error


def test_new_challenge_orders_are_random_and_complete():
    orders = {tuple(challenge_mod.new_challenge("sequence")["steps"]) for _ in range(60)}
    assert len(orders) > 1
    assert all(sorted(o) == sorted(challenge_mod.CHALLENGES) for o in orders)
    assert challenge_mod.new_challenge()["type"] in challenge_mod.CHALLENGES  # default is unchanged


def test_genuine_person_doing_all_three_moves_passes(client):
    _, final, err = run_seq(client, "genuine", seed=301)
    assert err is None
    d = final["modules"]["challenge"]["details"]
    assert d["passed"] == 3 and d["total"] == 3
    assert final["verdict"] == "pass"


def test_missing_one_move_is_review_not_pass(client):
    _, final, _ = run_seq(client, "genuine", seed=302, skip={"turn_left"})
    assert final["modules"]["challenge"]["details"]["passed"] == 2
    assert final["verdict"] == "review"


def test_missing_two_moves_fails(client):
    _, final, _ = run_seq(client, "genuine", seed=303, skip={"turn_left", "turn_right"})
    assert final["modules"]["challenge"]["details"]["passed"] == 1
    assert final["verdict"] == "fail"


def test_replay_never_passes_a_sequence(client):
    _, final, _ = run_seq(client, "replay", seed=304)
    assert final["verdict"] != "pass"


def test_steps_reported_in_the_wrong_order_are_rejected(client):
    def swap(msgs):
        for m in msgs:
            if m["type"] == "challenge":
                m["steps"] = m["steps"][::-1]
        return msgs

    _, final, err = run_seq(client, "genuine", seed=305, mutate=swap)
    assert err is not None  # the server answers with an error message
    assert final["verdict"] != "pass"  # and no challenge evidence was accepted
    assert any(f["code"] == "challenge_skipped" for f in final["flags"])


def test_short_pulse_clip_is_analysed_with_low_confidence():
    import numpy as np

    from zerospoof.detectors import rppg

    t = np.arange(0, 6500, 33.0)  # 6.5 s: below the 8 s minimum, above 75% of it
    rois = np.tile(np.array([[120.0, 150.0, 110.0]]), (len(t), 3, 1)).reshape(len(t), 3, 3)
    r = rppg.analyze(t, rois, min_seconds=8.0)
    assert r.available and r.details.get("short_clip") and r.confidence < 0.5
    t2 = np.arange(0, 4000, 33.0)
    assert not rppg.analyze(t2, rois[: len(t2)], min_seconds=8.0).available


# ------------------------------------------------------------- detector robustness (real-world behaviour)
def _win(n=100):
    import numpy as np

    return np.arange(n) * 40.0, (0.0, n * 40.0)


def test_soft_blinks_are_counted_against_the_persons_own_baseline():
    import numpy as np

    t, w = _win()
    blink = np.full(100, 0.08)
    for i in (20, 60):
        blink[i : i + 3] = 0.45  # a soft blink: well under the old fixed 0.5 threshold
    ok, d = challenge_mod._check_step("blink_twice", t, np.zeros(100), blink, w)
    assert ok and d["blinks"] == 2


def test_one_slow_blink_or_squinting_is_not_two_blinks():
    import numpy as np

    t, w = _win()
    one = np.full(100, 0.08)
    one[30:45] = 0.7  # a single long blink
    assert challenge_mod._check_step("blink_twice", t, np.zeros(100), one, w)[1]["blinks"] == 1
    squint = np.full(100, 0.3)  # eyes half closed the whole time
    assert not challenge_mod._check_step("blink_twice", t, np.zeros(100), squint, w)[0]


def test_turn_is_judged_from_where_the_head_started():
    import numpy as np

    t, w = _win()
    blink = np.zeros(100)
    # head still at 28 degrees to the LEFT from the previous move, then swings to the right: a correct "turn right"
    y = np.concatenate([np.full(10, -28.0), np.linspace(-28, 22, 40), np.full(50, 22.0)])
    assert challenge_mod._check_step("turn_right", t, y, blink, w)[0]
    # starting centred and turning LEFT must not pass as "turn right"
    y2 = np.concatenate([np.zeros(10), np.linspace(0, -25, 40), np.full(50, -25.0)])
    assert not challenge_mod._check_step("turn_right", t, y2, blink, w)[0]
    # a tiny movement is not a turn
    assert not challenge_mod._check_step("turn_right", t, np.linspace(0, 6, 100), blink, w)[0]


# ------------------------------------------------------------------ depth can lower a verdict but never raise it
def test_depth_never_adds_positive_evidence(monkeypatch):
    import numpy as np

    from zerospoof.detectors import depth

    class Inp:
        name, shape = "x", [1, 3, 64, 64]

    class Fake:
        def __init__(self, out):
            self.out = out

        def get_inputs(self):
            return [Inp()]

        def run(self, *_):
            return [self.out[None]]

    yy, xx = np.mgrid[0:64, 0:64]
    face_like = 100.0 * np.exp(-(((xx - 32) ** 2 + (yy - 32) ** 2) / 300.0))  # strong relief
    patch = np.zeros((128, 128), np.uint8)
    monkeypatch.setattr(depth, "_session", lambda: Fake(face_like))
    r = depth.analyze([patch] * 3)
    assert r.score <= 0.5 and r.details["raw_score"] > 0.9  # high raw score is capped to neutral
    monkeypatch.setattr(depth, "_session", lambda: Fake(np.zeros((64, 64))))
    flat = depth.analyze([patch] * 3)
    assert flat.score < 0.25 and any(f["code"] == "flat_surface" for f in flat.flags)  # flat surface still lowers


def test_depth_alone_does_not_unlock_a_pass():
    from zerospoof.detectors import ModuleResult

    mods = {"moire": ModuleResult("moire", 0.95, 0.9), "depth": ModuleResult("depth", 0.5, 0.8)}
    v = fusion.decide(mods, 30.0, True)
    assert v.verdict != "pass" and any("independent evidence" in r for r in v.reasons)
