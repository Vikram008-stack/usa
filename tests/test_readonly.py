import importlib

import pytest
from fastapi.testclient import TestClient

from anchorline_app import brain, store


@pytest.fixture
def ro_app(monkeypatch):
    monkeypatch.setenv("ANCHORLINE_READONLY", "1")
    from anchorline_app import api
    importlib.reload(api)
    brain.ensure_initialised()
    yield api
    monkeypatch.delenv("ANCHORLINE_READONLY")
    importlib.reload(api)


def test_no_mutating_route_survives(ro_app):
    bad = [r.path for r in ro_app.app.router.routes if "POST" in (getattr(r, "methods", None) or ()) or str(getattr(r, "path", "")).endswith("export.xlsx")]
    assert bad == ["/api/chat"]  # the text-only help chatbot is the single POST route; it has no tools and cannot change state


@pytest.mark.parametrize("path", ["/api/mode", "/api/kill-switch", "/api/approve-strategy", "/api/brain/draft", "/api/brain/activate/1", "/api/news/x/explain"])
def test_mutations_return_405_or_404(ro_app, path):
    c = TestClient(ro_app.app)
    assert c.post(path, json={}, headers={"X-Anchorline": "1"}).status_code in (404, 405)


def test_readonly_flag_reported_and_pages_still_work(ro_app):
    c = TestClient(ro_app.app)
    assert c.get("/api/dashboard").json()["readonly"] is True
    for p in ("overview", "news", "positions", "health", "audit", "brain", "fin-matrix", "backtest"):
        assert c.get("/api/" + p).status_code == 200


def test_pg_mode_refuses_writes(monkeypatch):
    monkeypatch.setenv("ANCHORLINE_PG_URL", "postgresql://u:p@localhost/x")
    with pytest.raises(PermissionError):
        store.ex("INSERT INTO api_errors(ts) VALUES('x')")
