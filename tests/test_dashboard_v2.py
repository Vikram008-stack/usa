"""Acceptance tests for the six-menu dashboard: drill-down counts, event timeline, trade tracing, persisted health, roles, redirects, reconciliation."""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from anchorline_app import brain, store, views

NOW = datetime.now(timezone.utc)


def ev(i, status, stage, sym="AAPL", reason="r", received=None, s2=None, cfg=1):
    j = {"config_version": cfg, "event_id": f"NEWS-{i}-{sym}", "symbol": sym, "inputs": {}, "status": status, "reason": reason, "final_stage": stage,
         "stage1": {"category": "B", "subcategory": "Business expansion", "sentiment": "positive", "news_score": 70, "credibility": 80, "materiality": 60, "freshness": 100, "confirmation": 70, "identity": {"status": "CONFIRMED", "rule": "alias_in_headline", "reason": "ok"}}}
    if s2:
        j["stage2"] = s2
    store.ex("INSERT INTO news_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
             (f"NEWS-{i}-{sym}", str(i), sym, f"{sym} headline {i}", "wire", "http://x", (received or NOW).isoformat(), (received or NOW).isoformat(), "B", "Business expansion", "positive",
              80, 60, 1, 70, stage, status, "d", cfg, json.dumps(j)))


@pytest.fixture
def client():
    brain.ensure_initialised()
    from anchorline_app import api
    return TestClient(api.app)


def seed():
    ev(1, "REJECTED_LOW_SCORE", "stage1")
    ev(2, "REJECTED_LOW_SCORE", "stage1", "MSFT")
    s2 = {"company_score": 40, "event_score": 47, "company_band": "Low", "event_band": "Low", "matrix_decision": "Reject", "comparable": {"n": 50, "exp_net": -0.002, "ci_low": -0.004, "ci_high": 0.0}}
    ev(3, "REJECTED_LOW_SCORE", "stage2", "NVDA", "investment matrix: Reject (company Low/event Low)", s2=s2)
    ev(4, "WATCHLIST", "stage2", "AMD", s2=s2)
    ev(5, "BLOCKED_INSUFFICIENT_EVIDENCE", "stage2", "TSLA", "only 3 comparable events (need 30)")
    ev(6, "QUALIFIED", "stage4", "KO", "Standard allocation, 10 shares")
    ev(7, "REJECTED_LOW_SCORE", "stage2", "OLD", "x", received=NOW - timedelta(days=5), s2=s2)


def test_1_every_count_opens_exactly_its_events(client):
    seed()
    o = client.get("/api/v2/overview?scope=all").json()
    nonzero = 0
    for row in o["stages_all_time"]:
        for b in ("reached", "passed", "waited", "watchlist", "stopped"):
            r = client.get(f"/api/v2/events?scope=all&at={row['stage']}&bucket={b}").json()
            assert r["count"] == row[b], (row["stage"], b)
            nonzero += row[b] > 0
    assert nonzero >= 6
    stopped2 = client.get("/api/v2/events?scope=all&at=2&bucket=stopped").json()["items"]
    assert {e["symbol"] for e in stopped2} == {"NVDA", "TSLA", "OLD"}
    t = client.get("/api/v2/events/NEWS-3-NVDA").json()
    assert t["event"]["source"] == "wire" and t["event"]["symbol"] == "NVDA" and t["rubric_version"] == 1
    assert t["outcome_kind"] == "failed_rule" and "Reject" in t["plain_english"]
    inv = [x for x in t["timeline"] if x["title"].startswith("Investment")][0]
    assert inv["verdict"] == "failed" and inv["threshold"] and inv["rubric_version"] == 1
    assert [x for x in t["timeline"] if x["title"].startswith("Risk")][0]["verdict"] == "not reached"
    assert client.get("/api/v2/events/NEWS-5-TSLA").json()["outcome_kind"] == "insufficient_evidence"   # distinct from a failed rule
    assert client.get("/api/v2/events/NEWS-4-AMD").json()["outcome_kind"] == "watchlist"


def test_session_filter_and_labels(client):
    seed()
    s = client.get("/api/v2/overview").json()
    assert s["scope_label"].startswith("session") and s["events_all_time"] == 7 and s["events_in_scope"] <= 6
    assert client.get("/api/v2/events?scope=session").json()["count"] == s["events_in_scope"]


def test_2_closed_trade_traces_back_and_partial_fills_do_not_inflate(client):
    seed()
    store.ex("INSERT INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,target_price,stop_price,deadline,exit_price,exit_time,exit_reason,pnl,last_price,client_order_id) "
             "VALUES('NEWS-6-KO','KO','B','shadow','closed',10,50,?,52,49,?,51,?,'target',10,51,'shadow-NEWS-6-KO')", (NOW.isoformat(), NOW.isoformat(), NOW.isoformat()))
    for i in (1, 2):   # two partial fills of one order
        store.ex("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (f"fill-{i}", f"b{i}", "KO", "buy", 5, "x", "filled", NOW.isoformat(), NOW.isoformat(), 5, 50, "{}"))
    o = client.get("/api/v2/overview").json()["portfolio"]["cycles"]
    assert o["completed"] == 1 and o["target"] == 20
    p = client.get("/api/v2/portfolio").json()
    c = p["closed"][0]
    assert c["event_id"] == "NEWS-6-KO" and c["event_link"] == "#decisions/NEWS-6-KO"
    t = client.get("/api/v2/events/NEWS-6-KO").json()
    assert t["linked"]["positions"][0]["symbol"] == "KO"
    assert p["summary"]["realised"] == 10 and p["exposure"]["cap_single_stock_pct"] == 0.10


def test_3_health_uses_persisted_timestamps_not_page_opens(client):
    old = (NOW - timedelta(hours=3)).isoformat()
    store.ex("INSERT OR REPLACE INTO worker_heartbeat(id,ts,detail) VALUES(1,?,?)", (old, json.dumps({"owner": "github-actions", "last_sync_at": old, "last_sync_ok": True, "last_poll_at": old, "interval_s": 600})))
    for _ in range(3):
        s = client.get("/api/v2/system").json()
    w = s["worker"]
    assert w["running"] is False and w["last_successful_sync"] == old and w["location"] == "cloud"
    assert s["cloud_note"]                                            # no verified cloud run recorded -> stated explicitly
    store.state_set("last_cloud_run", {"ts": old, "run_id": "1", "ok": True})
    assert client.get("/api/v2/system").json()["cloud_note"] is None
    assert "HISTORICAL" in client.get("/api/v2/strategy/compare?draft=1").json().get("label", "HISTORICAL")


KEYS = json.dumps({"kk": {"role": "karthik", "name": "Karthik"}, "aa": {"role": "anand", "name": "Anand"},
                   "fa": {"role": "family", "family": "alpha", "name": "Alpha"}, "fb": {"role": "family", "family": "beta", "name": "Beta"}})
FAMS = json.dumps({"alpha": {"name": "Alpha", "allocation_usd": 25000}, "beta": {"name": "Beta", "allocation_usd": 75000}})


def test_4_roles_and_direct_links(client, monkeypatch):
    seed()
    monkeypatch.setenv("ANCHORLINE_ACCESS", KEYS)
    monkeypatch.setenv("ANCHORLINE_FAMILIES", FAMS)
    H = lambda k: {"x-anchorline-key": k}
    assert client.get("/api/v2/overview").status_code == 401
    assert client.get("/api/v2/overview", headers=H("wrong")).status_code == 401
    assert client.get("/api/v2/events", headers=H("kk")).status_code == 200
    # Anand: overview/portfolio/reports only, no inbox, nothing else
    assert client.get("/api/v2/overview", headers=H("aa")).status_code == 200
    assert client.get("/api/v2/portfolio", headers=H("aa")).status_code == 200
    r = client.get("/api/v2/reports", headers=H("aa")).json()
    assert r["instructions"] is None and r["instructions_restricted"] is True
    assert client.get("/api/v2/reports", headers=H("kk")).json()["instructions"] is not None
    for path in ("/api/v2/events", "/api/news", "/api/brain", "/api/positions", "/api/v2/system", "/api/dashboard"):
        assert client.get(path, headers=H("aa")).status_code == 403, path
    # families: own record only, never another family's, no firm-wide data
    a = client.get("/api/v2/my-portfolio", headers=H("fa")).json()
    b = client.get("/api/v2/my-portfolio", headers=H("fb")).json()
    assert a["family"] == "alpha" and a["allocated"] == 25000 and b["allocated"] == 75000
    assert client.get("/api/v2/my-portfolio?family=beta", headers=H("fa")).json()["family"] == "alpha"   # a URL parameter cannot switch family
    for path in ("/api/v2/overview", "/api/v2/portfolio", "/api/v2/reports", "/api/v2/events", "/api/news", "/api/positions", "/api/orders", "/api/daily-reports", "/api/daily-reports/2026-12-10.pdf", "/api/chat"):
        assert client.get(path, headers=H("fa")).status_code in (403, 404, 405), path
    assert client.get("/api/v2/me", headers=H("fa")).json()["role"] == "family"


def test_4b_old_links_redirect_and_mobile_nav():
    html = (Path(__file__).resolve().parent.parent / "anchorline_app" / "static" / "index.html").read_text(encoding="utf-8")
    red = dict(re.findall(r'(\w+):"([^"]+)"', re.search(r"const REDIR=\{(.*?)\};", html, re.S).group(1)))
    for old in ("action", "command", "overview", "investment", "risk", "buy", "positions", "backtest", "rubrics", "brain", "health", "audit"):
        assert old in red, old
    assert red["action"] == "today" and red["positions"] == "holdings" and red["overview"] == "today"
    nav = re.search(r"const NAV=\[(.*?)\];", html, re.S).group(1)
    assert nav.count("[\"") == 6
    assert "@media(max-width:700px)" in html


def test_5_reconcile_old_and_new_totals_on_one_snapshot(client):
    seed()
    store.ex("INSERT INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,exit_price,exit_time,pnl,last_price,client_order_id) "
             "VALUES('NEWS-6-KO','KO','B','shadow','closed',10,50,?,51,?,10,51,'s1')", (NOW.isoformat(), NOW.isoformat()))
    store.ex("INSERT INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,last_price,client_order_id) VALUES('NEWS-6-KO','KO','B','shadow','open',10,50,?,52,'s2')", (NOW.isoformat(),))
    old = client.get("/api/dashboard").json()
    new = client.get("/api/v2/overview?scope=all").json()
    po, pn = old["portfolio"], new["portfolio"]
    assert abs(po["equity"] - pn["value"]) < 1e-9 and abs(po["cash"] - pn["cash"]) < 1e-9
    assert abs(po["realised"] - pn["realised"]) < 1e-9 and po["open_count"] == pn["open_count"]
    for o, n in zip(old["pipeline"][:4], new["stages_all_time"]):
        assert o["received"] == n["reached"] and o["rejected"] == n["stopped"] and o["pending"] == n["waited"] + n["watchlist"] and o["approved"] == n["passed"], n["stage"]
