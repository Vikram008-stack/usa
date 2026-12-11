"""Four-screen API: honest quiet-day sentence, broker-status separation, connection checks, role enforcement."""
import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from anchorline_app import brain, store
from tests.test_dashboard_v2 import NOW, ev, seed


@pytest.fixture
def client():
    brain.ensure_initialised()
    from anchorline_app import api
    return TestClient(api.app)


def test_today_sentences_come_from_the_records(client):
    seed()
    t = client.get("/api/v2/today").json()
    assert t["funnel_sentence"].startswith("6 events reviewed.") and "reached investment analysis" in t["funnel_sentence"] and t["funnel_sentence"].endswith("No buy orders followed.")
    assert t["sentence"].startswith("Today we reviewed 6 news events, bought 0 stocks and closed 0 trades.")
    assert t["status"]["startup"]["label"].endswith("UNVERIFIED") and t["completed"]["pilot"] == 0 and t["completed"]["target"] == 20
    assert t["portfolio"]["value"] == 100000.0


def test_feed_groups_and_reasons(client):
    seed()
    f = client.get("/api/v2/feed").json()
    assert f["counts"]["Watching"] == 1 and f["counts"]["Order failed"] == 0 and sum(f["counts"].values()) == 6
    nv = [i for i in f["items"] if i["symbol"] == "NVDA"][0]
    assert "lost money after costs" in nv["reason"] and "Stage 2" not in nv["reason"]
    assert client.get("/api/v2/feed?group=Watching").json()["items"][0]["symbol"] == "AMD"


def test_shadow_and_paper_and_test_kept_apart(client):
    seed()
    store.ex("INSERT INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,last_price,client_order_id,stop_price,target_price) VALUES('NEWS-6-KO','KO','B','shadow','open',10,50,?,50,'s1',48,55)", (NOW.isoformat(),))
    h = client.get("/api/v2/holdings").json()
    assert h["holdings"][0]["label"] == "Shadow simulation" and h["cycles"]["completed"] == 0
    f = client.get("/api/v2/feed").json()
    ko = [i for i in f["items"] if i["symbol"] == "KO"][0]
    assert "Shadow simulation" in ko["broker"] and "Alpaca filled" not in ko["broker"]


def test_paper_fill_text_only_after_confirmed_fill(client):
    seed()
    store.state_set("mode", "P")
    store.ex("INSERT INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,last_price,client_order_id,stop_price,target_price) VALUES('NEWS-6-KO','KO','P','strategy_paper','pending_entry',10,50,?,50,'AL-X',48,55)", (NOW.isoformat(),))
    ko = [i for i in client.get("/api/v2/feed").json()["items"] if i["symbol"] == "KO"][0]
    assert "waiting for fill" in ko["broker"] and "Alpaca filled" not in ko["broker"]
    store.ex("UPDATE positions SET status='open' WHERE client_order_id='AL-X'")
    ko = [i for i in client.get("/api/v2/feed").json()["items"] if i["symbol"] == "KO"][0]
    assert "Alpaca filled (buy)" in ko["broker"]


def test_connections_news_ok_paper_failed_and_unverified_execution(client):
    now = datetime.now(timezone.utc).isoformat()
    store.state_set("connection_checks", {"alpaca_news": {"status": "Connected", "reason": "HTTP 200", "checked_at": now, "last_success_at": now},
                                          "alpaca_paper": {"status": "Check failed", "reason": "account: HTTP 401 (authentication rejected)", "checked_at": now, "last_success_at": None}})
    c = client.get("/api/v2/connections").json()
    rows = {r["cap"]: r for r in c["rows"]}
    assert rows["alpaca_news"]["status"] == "Connected" and rows["alpaca_paper"]["status"] == "Check failed" and "401" in rows["alpaca_paper"]["reason"]
    assert rows["alpaca_paper"]["impact"] and "paused" in rows["alpaca_paper"]["impact"]
    assert c["attention"]["count"] >= 1
    store.state_set("connection_checks", {"alpaca_paper": {"status": "Connected", "reason": "readable", "checked_at": now, "last_success_at": now}})
    e = {r["cap"]: r for r in client.get("/api/v2/connections").json()["rows"]}["alpaca_paper"]["extra"]
    assert e["paper_account"] == "Connected" and e["buy_execution"] == "Unverified" and e["sell_execution"] == "Unverified"


def test_opening_dashboard_never_moves_last_success(client):
    now = datetime.now(timezone.utc).isoformat()
    store.state_set("connection_checks", {"alpaca_news": {"status": "Check failed", "reason": "timed out", "checked_at": now, "last_success_at": "2026-12-10T10:00:00+00:00"}})
    before = store.state_get("connection_checks")
    client.get("/api/v2/connections")
    client.get("/api/v2/today")
    assert store.state_get("connection_checks") == before
    r = {x["cap"]: x for x in client.get("/api/v2/connections").json()["rows"]}["alpaca_news"]
    assert r["last_worked_note"].startswith("Last worked at") and r["status"] == "Check failed"


def test_roles_new_endpoints(client, monkeypatch):
    monkeypatch.setenv("ANCHORLINE_ACCESS", json.dumps({"kk": {"role": "karthik", "name": "K"}, "aa": {"role": "anand", "name": "A"}, "fa": {"role": "family", "name": "F", "family": "alpha"}}))
    H = lambda k: {"x-anchorline-key": k}
    seed()
    a = client.get("/api/v2/today", headers=H("aa"))
    assert a.status_code == 200 and "owner_sentence" in a.json() and "feed" not in a.json() and "audit" not in a.json()
    for p in ("/api/v2/feed", "/api/v2/holdings", "/api/v2/reports-rules", "/api/v2/connections", "/api/v2/trade/NEWS-6-KO"):
        assert client.get(p, headers=H("aa")).status_code == 403, p
        assert client.get(p, headers=H("fa")).status_code == 403, p
    assert client.post("/api/v2/connections/check", headers=H("aa")).status_code == 403
    assert client.get("/api/v2/today", headers=H("fa")).status_code == 403
    assert client.get("/api/v2/feed", headers=H("kk")).status_code == 200
