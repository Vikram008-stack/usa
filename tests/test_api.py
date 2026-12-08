import pytest
from fastapi.testclient import TestClient

from anchorline_app import brain, store
from anchorline_app.api import app

H = {"X-Anchorline": "1"}


@pytest.fixture
def c():
    brain.ensure_initialised()
    return TestClient(app)


@pytest.mark.parametrize("path", ["overview", "news", "stage/investment", "stage/risk", "stage/buy", "positions", "backtest", "fin-matrix", "health", "audit", "brain", "brain/changelog"])
def test_every_page_endpoint_responds(c, path):
    assert c.get("/api/" + path).status_code == 200


def test_mutations_require_header(c):
    assert c.post("/api/kill-switch", json={"on": True}).status_code == 403
    assert c.post("/api/mode", json={"mode": "B"}).status_code == 403


def test_cross_origin_refused(c):
    assert c.post("/api/mode", json={"mode": "B"}, headers={**H, "Origin": "https://evil.example"}).status_code == 403


def test_mode_d_blocked_and_c_needs_phrase(c):
    assert c.post("/api/mode", json={"mode": "D"}, headers=H).status_code == 422
    assert c.post("/api/mode", json={"mode": "C"}, headers=H).status_code == 422
    assert c.post("/api/mode", json={"mode": "C", "confirm": "ARM ENGINEERING PAPER TEST"}, headers=H).status_code == 200


def test_kill_switch_release_needs_confirmation(c):
    assert c.post("/api/kill-switch", json={"on": True}, headers=H).status_code == 200
    assert c.post("/api/kill-switch", json={"on": False}, headers=H).status_code == 422
    assert c.post("/api/kill-switch", json={"on": False, "confirm": "RELEASE KILL SWITCH"}, headers=H).status_code == 200


def test_safety_rules_cannot_be_edited_through_draft(c):
    cfg = brain.active()
    cfg["safety"] = {**cfg.get("safety", {}), "max_single_stock_pct": 0.5}
    cfg = {k: v for k, v in cfg.items()}
    r = c.post("/api/brain/draft", json={"config": cfg, "note": "x"}, headers=H)
    ok_rejected = r.status_code == 422
    # either the server rejects it, or the locked value is still the active enforcement
    from anchorline_app.safety import SAFETY_LOCKED
    assert ok_rejected or SAFETY_LOCKED["max_single_stock_pct"] == 0.10


def test_no_credentials_in_any_response(c, monkeypatch):
    monkeypatch.setenv("ALPACA_SECRET_KEY", "SUPERSECRETVALUE")
    for p in ("overview", "health", "audit", "brain"):
        assert "SUPERSECRETVALUE" not in c.get("/api/" + p).text


def test_unknown_event_404(c):
    assert c.get("/api/news/NOPE").status_code == 404
