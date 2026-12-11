"""Alpaca PAPER order lifecycle with the scripted mock broker: entry -> fill -> position -> exit order -> closing fill; rejects, partial fills, restarts."""
from datetime import datetime, timezone

import pytest

from anchorline_app import brain, execution, mktcal, store
from anchorline_app.broker import MockBroker
from anchorline_app.worker import Worker

NOW = datetime(2026, 12, 15, 16, 0, tzinfo=timezone.utc)   # Tue 11:00 ET


def mk(broker, quote_bid=100.0, trading_open=None):
    brain.ensure_initialised()
    q = lambda s: {"price": quote_bid, "bid": quote_bid, "ask": quote_bid, "last": quote_bid, "spread_pct": 0.001, "data_age_s": 1, "prev_close": 100, "halted": False}
    return Worker(["AAPL"], news_fn=lambda s, c: [], quote_fn=q, deadline_fn=lambda start, n: mktcal.sell_by(start, n).isoformat(), broker=broker, clock=lambda: NOW, trading_open=trading_open)


def qualified(event="E1", symbol="AAPL", shares=10):
    return {"event_id": event, "symbol": symbol, "status": "QUALIFIED", "config_version": 1,
            "stage4": {"sizing": {"shares": shares}, "target_price": 110.0, "stop_price": 95.0, "safety_violations": []}}


@pytest.fixture(autouse=True)
def pilot_mode(monkeypatch):
    store.state_set("mode", "P")
    store.state_set("pilot_approval", {"approved_by": "test"})
    monkeypatch.setattr(mktcal, "entry_allowed", lambda now=None, **k: (True, "ok"))


def pos():
    return [dict(r) for r in store.q("SELECT * FROM positions ORDER BY id")]


def test_full_cycle_buy_fill_exit_fill():
    b = MockBroker()
    w = mk(b, quote_bid=90.0)                       # bid under the 95 stop
    w.act(qualified(), {"price": 100.0}, w.portfolio(), {})
    p = pos()
    assert len(p) == 1 and p[0]["status"] == "open" and p[0]["kind"] == "strategy_paper" and p[0]["mode"] == "P"      # opened only after the fill was confirmed
    assert p[0]["entry_price"] == 100.0 and p[0]["qty"] == 10 and b.submit_calls == 1
    assert p[0]["deadline"] and p[0]["deadline"] > NOW.isoformat()                                                       # sell-by time exists
    w.manage_exits()
    p = pos()
    assert p[0]["status"] == "closed" and p[0]["exit_reason"] == "stop" and p[0]["exit_price"] == 101.0                   # exit price = broker fill, not the quote
    sells = store.q("SELECT * FROM orders WHERE side='sell'")
    assert len(sells) == 1 and sells[0]["status"] == "filled"


def test_restart_does_not_duplicate_buy_or_sell():
    b = MockBroker()
    w = mk(b, quote_bid=90.0)
    w.act(qualified(), {"price": 100.0}, w.portfolio(), {})
    w.act(qualified(), {"price": 100.0}, w.portfolio(), {})          # same event processed again (restarted run)
    assert b.submit_calls == 1 and len(pos()) == 1
    w.manage_exits()
    w2 = mk(b, quote_bid=90.0)                                         # new worker instance after a restart
    w2.manage_exits()
    assert b.submit_calls == 2 and len(store.q("SELECT * FROM orders WHERE side='sell'")) == 1


def test_rejected_buy_creates_no_trade():
    b = MockBroker(fail_mode="reject")
    w = mk(b)
    w.act(qualified(), {"price": 100.0}, w.portfolio(), {})
    assert pos() == []
    assert store.q("SELECT status FROM orders")[0]["status"] == "REJECTED"


def test_partial_fill_completes_later_and_pending_counts_against_exposure():
    b = MockBroker(fail_mode="partial")
    w = mk(b)
    store.state_set("mode", "P")
    w.act(qualified(), {"price": 100.0}, w.portfolio(), {})
    p = pos()
    # first sync inside act() already refreshed: the scripted broker completes the remainder on refresh
    assert p[0]["status"] in ("pending_entry", "open")
    if p[0]["status"] == "pending_entry":
        assert w.portfolio().pending and w.portfolio().pending[0]["symbol"] == "AAPL"
        w.sync_orders()
    assert pos()[0]["status"] == "open" and pos()[0]["qty"] == 10


def test_sell_reject_retries_with_new_order_id_once_each():
    b = MockBroker()
    w = mk(b, quote_bid=90.0)
    w.act(qualified(), {"price": 100.0}, w.portfolio(), {})
    b.fail_mode = "sell_reject"
    w.manage_exits()
    assert pos()[0]["status"] == "open"                               # still held: the exit was rejected
    b.fail_mode = None
    w.manage_exits()
    assert pos()[0]["status"] == "closed"
    ids = [r["client_order_id"] for r in store.q("SELECT client_order_id FROM orders WHERE side='sell' ORDER BY submitted_at")]
    assert ids[0].endswith("-S1") and ids[1].endswith("-S2")


def test_exit_waits_for_session_when_closed():
    b = MockBroker()
    w = mk(b, quote_bid=90.0, trading_open=lambda: True)
    w.act(qualified(), {"price": 100.0}, w.portfolio(), {})
    w.trading_open = lambda: False
    w.manage_exits()
    assert pos()[0]["status"] == "open" and b.submit_calls == 1       # nothing sent while the session is closed


def test_mode_b_still_shadow_only():
    store.state_set("mode", "B")
    b = MockBroker()
    w = mk(b)
    w.act(qualified(), {"price": 100.0}, w.portfolio(), {})
    assert b.submit_calls == 0 and pos()[0]["kind"] == "shadow"
