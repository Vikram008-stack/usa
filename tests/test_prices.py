from fastapi.testclient import TestClient

from anchorline_app import api, prices


def test_payload_shape_and_honest_label(monkeypatch):
    monkeypatch.setattr(prices, "series", lambda s: [("2026-12-02", 100.0, 110.0), ("2026-12-03", 101.0, 111.0), ("2026-12-04", 102.0, None)])
    p = prices.payload("AXP")
    assert p["as_of"] == "2026-12-04" and p["close"] == [100.0, 101.0, 102.0]
    assert p["last_close_raw"] == 102.0  # falls back to the adjusted close only when the raw close is missing
    assert abs(p["day_change_pct"] - (102 / 101 - 1)) < 1e-12
    assert "not a live quote" in p["source"]


def test_no_history_returns_none(monkeypatch):
    monkeypatch.setattr(prices, "series", lambda s: [])
    assert prices.payload("ZZZZ") is None


def test_route_validates_symbol_and_404(monkeypatch):
    monkeypatch.setattr(prices, "series", lambda s: [])
    c = TestClient(api.app)
    assert c.get("/api/prices/bad symbol!").status_code in (400, 404)
    assert c.get("/api/prices/ZZZZ").status_code == 404
    assert not prices.SYMBOL_RE.match("A;DROP")
