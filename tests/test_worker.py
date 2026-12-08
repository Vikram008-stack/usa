from datetime import datetime, timedelta, timezone

from anchorline_app import brain, execution, store
from anchorline_app.broker import MockBroker
from anchorline_app.worker import Worker

NOW = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
DEADLINE = lambda start, n: (start + timedelta(days=3)).isoformat()


def quote(price=100.0, spread=0.001):
    return lambda sym: {"price": price, "last": price, "bid": price * (1 - spread / 2), "ask": price, "spread_pct": spread,
                        "data_age_s": 1.0, "prev_close": price, "halted": False}


def art(i="1", head="Apple announces record buyback", sym="AAPL"):
    return {"id": i, "symbols": [sym], "headline": head, "summary": "", "source": "x", "url": "u", "created_at": NOW.isoformat()}


def mk(news, q=quote(), broker=None):
    brain.ensure_initialised()
    return Worker(["AAPL", "MSFT"], news_fn=lambda s, c: news, quote_fn=q, deadline_fn=DEADLINE, broker=broker, clock=lambda: NOW)


def test_duplicate_delivery_processed_once():
    w = mk([art(), art()])
    w.tick()
    w.tick()
    assert store.q("SELECT COUNT(*) c FROM news_events")[0]["c"] == 1


def test_missing_quote_is_blocked_not_zero():
    w = mk([art()], q=lambda s: None)
    w.tick()
    r = store.q("SELECT status FROM news_events")[0]
    assert r["status"] == "BLOCKED_MISSING_DATA"
    assert store.q("SELECT COUNT(*) c FROM positions")[0]["c"] == 0


def test_quote_exception_does_not_crash_and_logs_no_payload():
    def boom(s):
        raise RuntimeError("secret-key-123")
    w = mk([art()], q=boom)
    w.tick()
    errs = store.q("SELECT message FROM api_errors")
    assert errs and all("secret" not in e["message"] for e in errs)


def test_news_failure_logged_and_heartbeat_written():
    def bad(s, c):
        raise ConnectionError("key=abc")
    brain.ensure_initialised()
    w = Worker(["AAPL"], news_fn=bad, quote_fn=quote(), deadline_fn=DEADLINE, clock=lambda: NOW)
    w.tick()
    assert store.q("SELECT ok FROM ingestion_log")[0]["ok"] == 0
    assert store.q("SELECT 1 FROM worker_heartbeat")
    assert all("abc" not in (e["message"] or "") for e in store.q("SELECT message FROM api_errors"))


def test_shadow_exit_on_stop_and_deadline():
    brain.ensure_initialised()
    store.ex("INSERT INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,target_price,stop_price,deadline,last_price,client_order_id)"
             " VALUES('E1','AAPL','B','shadow','open',10,100,?,110,95,?,100,'s1')", (store.now(), (NOW + timedelta(days=3)).isoformat()))
    store.ex("INSERT INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,target_price,stop_price,deadline,last_price,client_order_id)"
             " VALUES('E2','MSFT','B','shadow','open',10,100,?,110,50,?,100,'s2')", (store.now(), (NOW - timedelta(hours=1)).isoformat()))
    w = Worker(["AAPL", "MSFT"], news_fn=lambda s, c: [], quote_fn=quote(90.0), deadline_fn=DEADLINE, clock=lambda: NOW)
    assert w.manage_exits() == 2
    rs = {r["event_id"]: r["exit_reason"] for r in store.q("SELECT * FROM positions")}
    assert rs == {"E1": "stop", "E2": "max_hold_3_trading_days"}


def test_deadline_exit_happens_even_without_quote():
    store.ex("INSERT INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,target_price,stop_price,deadline,last_price,client_order_id)"
             " VALUES('E2','MSFT','B','shadow','open',10,100,?,110,95,?,100,'s2')", (store.now(), (NOW - timedelta(hours=1)).isoformat()))
    w = Worker(["MSFT"], news_fn=lambda s, c: [], quote_fn=lambda s: None, deadline_fn=DEADLINE, clock=lambda: NOW)
    assert w.manage_exits() == 1


def test_mode_b_never_sends_orders_even_with_broker():
    b = MockBroker()
    w = mk([art()], broker=b)
    w.tick()
    assert b.submit_calls == 0


def test_kill_switch_trips_on_reconciliation_mismatch():
    execution.set_mode("C", confirm=execution.ARM_PHRASE) if False else store.state_set("mode", "C")
    b = MockBroker()
    b._pos["TSLA"] = 5  # broker holds something the ledger does not know
    w = Worker(["AAPL"], news_fn=lambda s, c: [], quote_fn=quote(), deadline_fn=DEADLINE, broker=b, clock=lambda: NOW)
    brain.ensure_initialised()
    w.tick()
    assert execution.kill_switch_on()


def test_live_quote_uses_iex_by_default_and_parses_snapshot(monkeypatch):
    from anchorline_app import worker as W
    seen = {}

    def fake(url, params, headers):
        seen["params"] = params
        return {"latestQuote": {"bp": 99.9, "ap": 100.1}, "latestTrade": {"p": 100.0, "t": "2026-12-08T18:49:27Z"}, "prevDailyBar": {"c": 99.0}}
    monkeypatch.setattr(W, "get_json", fake)
    monkeypatch.setattr(W, "alpaca_headers", lambda: {})
    monkeypatch.delenv("ALPACA_DATA_FEED", raising=False)
    q = W.fetch_quote("AAPL")
    assert seen["params"] == {"feed": "iex"} and q["prev_close"] == 99.0 and abs(q["spread_pct"] - 0.002) < 1e-6
    monkeypatch.setenv("ALPACA_DATA_FEED", "sip")
    W.fetch_quote("AAPL")
    assert seen["params"] == {"feed": "sip"}
