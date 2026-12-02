"""Regression tests for the hardening pass: webhook SSRF, telemetry replay, malformed input, bad weights."""
import json

import pytest
from fastapi.testclient import TestClient

from zerospoof import fusion
from zerospoof.config import settings
from zerospoof.main import app

from .test_api import KEY, run_session  # noqa: F401  (reuse the helper)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


# ---------------------------------------------------------------- webhook SSRF
@pytest.mark.parametrize("url", [
    "http://169.254.169.254/latest/meta-data/",   # cloud metadata, blocked in every environment
    "http://[fe80::1]/",
    "http://0.0.0.0/",
    "ftp://example.com/x",
    "http://user:pass@example.com/",
])
def test_webhook_url_always_rejected(client, url):
    r = client.post("/v1/webhooks", json={"url": url}, headers=KEY)
    assert r.status_code == 422, (url, r.text)


@pytest.mark.parametrize("url", ["http://127.0.0.1:9000/hook", "http://localhost/hook", "http://10.1.2.3/hook",
                                 "http://192.168.0.9/hook", "http://[::1]/hook"])
def test_private_webhook_targets_blocked_in_prod_mode_only(client, url, monkeypatch):
    monkeypatch.setattr(settings, "allow_private_webhooks", False)
    assert client.post("/v1/webhooks", json={"url": url}, headers=KEY).status_code == 422
    monkeypatch.setattr(settings, "allow_private_webhooks", True)  # local dev receiver must keep working
    assert client.post("/v1/webhooks", json={"url": url}, headers=KEY).status_code == 201


def test_webhook_delivery_rechecks_the_address(monkeypatch):
    """A hostname can change what it resolves to after it was registered (DNS rebinding)."""
    import asyncio
    from zerospoof import webhooks

    monkeypatch.setattr(settings, "allow_private_webhooks", False)
    monkeypatch.setattr(webhooks, "_resolve", lambda host: ["169.254.169.254"])
    sent = []

    class Boom:
        def __init__(self, *a, **k): sent.append("client created")

    monkeypatch.setattr(webhooks.httpx, "AsyncClient", Boom)
    audits = []

    class DB:
        def audit(self, *a, **k): audits.append(a[0] if a else k)

    hook = {"id": "wh_1", "url": "http://rebind.example/hook", "secret": "s", "events": ["*"]}
    asyncio.run(webhooks._send(DB(), "key", hook, "session.failed", {"id": "ses_1", "verdict": "fail"}))
    assert not sent, "must not even open a connection to a blocked address"
    assert audits and audits[0] == "webhook.delivery"


# ----------------------------------------------------------- telemetry replay
def test_resending_a_recorded_genuine_session_is_caught(client, monkeypatch):
    # the challenge type is random per session and changes the recording; pin it so "same recording" is exact
    from zerospoof import main
    monkeypatch.setattr(main.challenge_mod, "new_challenge",
                        lambda *a: {"type": "turn_left", "nonce": __import__("secrets").token_hex(8)})
    c1, f1 = run_session(client, "genuine", seed=21)
    assert f1["verdict"] == "pass"
    c2, f2 = run_session(client, "genuine", seed=21)  # byte-identical sensor data, fresh token
    assert f2["verdict"] == "fail"
    d = client.get(f"/v1/sessions/{c2['session_id']}", headers=KEY).json()
    assert any(f["code"] == "replayed_telemetry" for f in d["flags"])
    # a different genuine person is still fine
    _, f3 = run_session(client, "genuine", seed=22)
    assert f3["verdict"] == "pass"


# ------------------------------------------------------------ malformed input
BAD_MESSAGES = [
    '{"type":"video","frames":5}',
    '{"type":"video","frames":[{"t":NaN,"rois":[[1,2,3]]}]}',
    '{"type":"video","frames":[{"t":1,"rois":[[1,2,3]],"yaw":Infinity}]}',
    '{"type":"video","frames":[{"t":1,"rois":[[1,2,3]],"yaw":"x"}]}',
    '{"type":"video","frames":["x"]}',
    '{"type":"video","patches":5}',
    '{"type":"video","patches":[{"data":"AAAA","t":NaN}]}',
    '{"type":"audio","sr":"abc","pcm":"AA=="}',
    '{"type":"audio","sr":[1],"pcm":"AA=="}',
    '{"type":"audio","sr":16000,"pcm":5}',
    '{"type":"hello","fingerprint":"x","faceTracker":"no"}',
    '{"type":"challenge","nonce":"n","start":"a","end":2}',
    '[1,2,3]',
    '"just a string"',
    'null',
]


def test_malformed_messages_get_an_error_and_the_session_survives(client):
    created = client.post("/v1/sessions", json={}, headers=KEY).json()
    with client.websocket_connect(f"/ws?token={created['client_token']}") as ws:
        for raw in BAD_MESSAGES:
            ws.send_text(raw)
            reply = ws.receive_json()
            if raw.startswith('{"type":"hello"'):
                assert reply["type"] in ("ready", "error"), raw  # a lenient hello is acceptable
            else:
                assert reply["type"] == "error", (raw, reply)
        ws.send_text(json.dumps({"type": "ping"}))
        assert ws.receive_json()["type"] == "pong"


def test_nan_never_reaches_the_buffers():
    from zerospoof.engine import LiveSession, ProtocolError

    live = LiveSession("s", "k", None)
    with pytest.raises(ProtocolError):
        live.add_video({"frames": [{"t": float("nan"), "rois": [[1, 2, 3]]}]})
    with pytest.raises(ProtocolError):
        live.add_video({"frames": [{"t": 1.0, "rois": [[1, 2, 3]], "yaw": float("inf")}]})
    assert live.t == []


# ------------------------------------------------------------- weights loading
def test_incomplete_or_wrong_fusion_json_falls_back_to_defaults(tmp_path, monkeypatch):
    (tmp_path / "fusion.json").write_text(json.dumps({"w": {"rppg": 1.0}, "w_min": 1, "bias": 0}))
    monkeypatch.setattr(settings, "models_dir", tmp_path)
    fusion.load_weights.cache_clear()
    try:
        assert fusion.load_weights() == fusion.DEFAULT_WEIGHTS
        (tmp_path / "fusion.json").write_text(json.dumps({"w": {m: "x" for m in fusion.MODULES}, "w_min": 1, "bias": 0}))
        fusion.load_weights.cache_clear()
        assert fusion.load_weights() == fusion.DEFAULT_WEIGHTS
    finally:
        fusion.load_weights.cache_clear()


# ------------------------------------------------- extra checks for the hardening helpers
def test_short_sessions_are_never_compared_for_replay():
    from zerospoof.engine import LiveSession

    live = LiveSession("s", "k", None)
    live.add_video({"frames": [{"t": float(i), "rois": [[1, 2, 3]]} for i in range(5)]})
    assert live.telemetry_digest() is None  # too short to mean anything: two empty sessions must not "match"


def test_digest_is_stable_and_sensitive():
    from zerospoof.engine import LiveSession

    def make(delta=0.0):
        live = LiveSession("s", "k", None)
        live.add_video({"frames": [{"t": 40.0 * i, "rois": [[100 + (i % 5) + delta, 120, 90]]} for i in range(40)]})
        return live.telemetry_digest()

    assert make() == make()
    assert make() != make(0.01)


def test_valid_fusion_weights_are_accepted(tmp_path, monkeypatch):
    good = {"w": {m: 1.0 for m in fusion.MODULES}, "w_min": 2.0, "bias": 0.1}
    (tmp_path / "fusion.json").write_text(json.dumps(good))
    monkeypatch.setattr(settings, "models_dir", tmp_path)
    fusion.load_weights.cache_clear()
    try:
        w = fusion.load_weights()
        assert w["w_min"] == 2.0 and w["scale"] == 1.0 and w is not fusion.DEFAULT_WEIGHTS
    finally:
        fusion.load_weights.cache_clear()
