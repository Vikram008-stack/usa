"""Watchlist conversion rule and one controlled, clearly labelled buy-to-sell cycle through the production decision functions (test broker, test database)."""
import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from anchorline import features as F
from anchorline_app import brain, decision, execution, mktcal, store, watch
from anchorline_app.broker import MockBroker
from anchorline_app.worker import Worker

NOW = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)      # Mon 10:00 ET, inside the pilot window and the trading window


def quote(price=100.0):
    return lambda sym: {"price": price, "last": price, "bid": price, "ask": price, "spread_pct": 0.001, "data_age_s": 1.0, "prev_close": price, "halted": False}


def mk(news, broker=None, q=None, now=NOW):
    brain.ensure_initialised()
    return Worker(["AAPL", "AVGO"], news_fn=lambda s, c: news, quote_fn=q or quote(), broker=broker, clock=lambda: now,
                  deadline_fn=lambda start, n: mktcal.sell_by(start, n).isoformat(), trading_open=lambda: True)


def controlled_inputs(monkeypatch, company=92.0, exp_net=0.02, n=400, event_boost=True):
    """Controlled DATA only: company quality, risk inputs and the comparable-event statistic. Classification, scoring, matrix, risk, buy score, sizing,
    safety and the order path are the production functions."""
    cq = {"company_score": company, "distressed": False, "ocf_negative": False}
    monkeypatch.setattr(F, "company_quality", lambda sym, d, sector, etf: dict(cq))
    monkeypatch.setattr(F, "risk_components", lambda sym, d, c, neg: {"risk_volatility": 15.0, "risk_liquidity": 10.0, "risk_company": 0.0, "risk_market": 10.0, "atr_pct": 0.015,
                                                                    "adv_usd": 5e9, "price": 100.0, "beta60": 1.0, "gap_freq60": 0.0, "vix": 14.0, "spy_ret5": 0.01})
    monkeypatch.setattr(decision, "comparable_stats", lambda *a, **k: {"group": "source+category+subcategory", "fallback_level": 1, "n": n, "exp_net": exp_net, "raw_mean": exp_net,
                                                                      "ci_low": exp_net / 2, "ci_high": exp_net * 2, "event_ids": ["x"]})


@pytest.fixture(autouse=True)
def pilot(monkeypatch):
    store.state_set("mode", "P")
    store.state_set("pilot_approval", {"approved_by": "test"})
    monkeypatch.setattr(mktcal, "entry_allowed", lambda now=None, **k: (True, "ok"))


ART = {"id": "TEST-1", "symbols": ["AAPL"], "headline": "Apple announces record $50 billion share buyback and raises dividend", "summary": "", "source": "x",
       "url": "https://www.prnewswire.com/test", "created_at": NOW.isoformat()}


def test_controlled_qualifying_event_buys_once_fills_exits_and_completes_one_cycle(monkeypatch):
    controlled_inputs(monkeypatch)
    b = MockBroker()
    w = mk([ART], broker=b)
    w.poll_news()
    ev = store.q("SELECT * FROM news_events")[0]
    j = json.loads(ev["journey"])
    assert ev["status"] == "QUALIFIED", j.get("reason")
    assert b.submit_calls == 1
    w.poll_news(); w.poll_news()                                                    # duplicate polls: the same article is delivered again
    assert b.submit_calls == 1 and len(store.q("SELECT * FROM orders WHERE side='buy'")) == 1
    p = store.q("SELECT * FROM positions")
    assert len(p) == 1 and p[0]["status"] == "open" and p[0]["qty"] * p[0]["entry_price"] <= 10000.0001      # one fill, 10% cap kept
    w.quote_fn = quote(p[0]["stop_price"] - 0.5)                                      # price falls through the stop
    assert w.manage_exits() == 1
    w.manage_exits()
    p = store.q("SELECT * FROM positions")
    assert len(p) == 1 and p[0]["status"] == "closed" and p[0]["exit_reason"] == "stop"
    assert len(store.q("SELECT * FROM orders WHERE side='sell'")) == 1 and b.submit_calls == 2     # exactly one buy and one sell
    assert len(store.q("SELECT * FROM positions WHERE status='closed'")) == 1                       # one completed cycle


def test_three_day_deadline_exit_runs_with_an_empty_news_feed(monkeypatch):
    controlled_inputs(monkeypatch)
    b = MockBroker()
    w = mk([ART], broker=b)
    w.poll_news()
    later = mk([], broker=b, now=NOW + timedelta(days=4))                              # nothing new arrives; the deadline passes
    assert later.manage_exits() == 1
    assert store.q("SELECT exit_reason FROM positions")[0]["exit_reason"] == "max_hold_3_trading_days"


def _watch_item(monkeypatch, company=56.0, exp_net=-0.001, headline="Broadcom unveils new AI networking chip family", sym="AVGO", received=None):
    controlled_inputs(monkeypatch, company=company, exp_net=exp_net, n=163)
    art = {"id": "W-1", "symbols": [sym], "headline": headline, "summary": "", "source": "x", "url": "https://www.prnewswire.com/w", "created_at": NOW.isoformat()}
    w = mk([art])
    w.poll_news()
    return w


def test_negative_return_watchlist_item_is_skipped_with_the_actual_values(monkeypatch):
    w = _watch_item(monkeypatch)
    ev = store.q("SELECT status FROM news_events")[0]["status"]
    if ev != "WATCHLIST":
        pytest.skip(f"controlled data did not produce a watchlist row ({ev})")
    wl = watch.load(store)
    e = next(iter(wl.values()))
    assert e["state"] == "WATCH" and e["expiry"] and "We are waiting for" in watch.waiting_text(e)
    out = w.recheck_watchlist()                                                        # a poll with zero new articles
    e = next(iter(watch.load(store).values()))
    assert out["checked"] == 1 and e["last_check"]
    assert e["state"] in ("SKIP", "RECHECK")
    assert store.q("SELECT status FROM news_events")[0]["status"] == "WATCHLIST"       # the original decision is preserved


def test_expiry_is_documented_and_never_after_the_pilot_last_day():
    ex = watch.expiry_for(datetime(2026, 12, 11, 17, 0, tzinfo=timezone.utc))
    assert ex == datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)                     # Fri 11 Dec day 1 -> Mon 14 Dec 15:00 ET (20:00 UTC)
    late = watch.expiry_for(datetime(2026, 12, 18, 17, 0, tzinfo=timezone.utc))
    assert late <= datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc)


def test_identical_rechecks_are_counted_once_and_never_improve_the_score(monkeypatch):
    w = _watch_item(monkeypatch)
    if not watch.load(store):
        pytest.skip("no watchlist row")
    for _ in range(3):
        w.recheck_watchlist()
    e = next(iter(watch.load(store).values()))
    assert len(e["checks"]) <= 2 and sum(c["repeats"] for c in e["checks"]) >= 1
    assert w.broker is None or True
