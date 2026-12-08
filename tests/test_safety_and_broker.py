import pytest

from anchorline_app import broker, safety, store
from anchorline_app.safety import Portfolio, Proposal


def prop(**kw):
    d = dict(symbol="AAPL", sector="Technology", price=100.0, notional=2000.0, stop_pct=0.01, adv_usd=5e9, spread_pct=0.0005, data_age_s=5.0)
    d.update(kw)
    return Proposal(**d)


def pf(**kw):
    d = dict(equity=100_000.0, cash=100_000.0)
    d.update(kw)
    return Portfolio(**d)


def test_clean_order_passes():
    assert safety.check_order(pf(), prop()) == []


@pytest.mark.parametrize("kw,needle", [
    (dict(price=4.5), "price below"), (dict(adv_usd=5e6), "dollar volume"), (dict(spread_pct=0.01), "spread above"),
    (dict(data_age_s=600.0), "stale"), (dict(data_age_s=None), "stale"), (dict(halted=True), "halted"), (dict(notional=0), "non-positive"),
])
def test_trading_risk_rules(kw, needle):
    assert any(needle in v for v in safety.check_order(pf(), prop(**kw)))


def test_excessive_volatility_shrinks_size_through_risk_budget():
    calm = safety.size_position(0.10, pf(), prop(stop_pct=0.01), 5e9)
    wild = safety.size_position(0.10, pf(), prop(stop_pct=0.08), 5e9)
    assert wild["final_notional"] < calm["final_notional"]
    assert wild["binding"] in ("risk_budget", "aggregate_open_risk_room")


def test_insufficient_cash_and_pending_orders_count():
    assert any("insufficient cash" in v for v in safety.check_order(pf(cash=1000.0), prop(notional=2000.0)))
    pending = [{"symbol": "MSFT", "sector": "Technology", "value": 99_000.0, "stop_pct": 0.0001}]
    assert any("insufficient cash" in v for v in safety.check_order(pf(pending=pending), prop(notional=2000.0)))


def test_stock_and_sector_concentration():
    assert any("single-stock" in v for v in safety.check_order(pf(), prop(notional=12_000.0)))
    pos = [{"symbol": f"T{i}", "sector": "Technology", "value": 8000.0, "stop_pct": 0.0001} for i in range(3)]   # 24%
    assert any("sector allocation" in v for v in safety.check_order(pf(positions=pos), prop(notional=2000.0)))


def test_daily_loss_and_drawdown_and_kill_switch():
    p = pf(equity=97_900.0, day_start_equity=100_000.0)
    assert any("daily portfolio loss" in v for v in safety.check_order(p, prop()))
    p2 = pf(equity=94_900.0)
    assert any("drawdown" in v for v in safety.check_order(p2, prop()))
    assert safety.should_trip_kill_switch(p2)
    assert any("KILL_SWITCH" in v for v in safety.check_order(pf(kill_switch=True), prop()))
    assert any("cannot be verified" in v for v in safety.check_order(pf(state_verified=False), prop()))


def test_max_positions_and_duplicates():
    pos = [{"symbol": f"S{i}", "sector": f"X{i}", "value": 500.0, "stop_pct": 0.001} for i in range(10)]
    assert any("maximum simultaneous" in v for v in safety.check_order(pf(positions=pos), prop()))
    dup = [{"symbol": "AAPL", "sector": "Technology", "value": 500.0, "stop_pct": 0.001}]
    assert any("duplicate" in v for v in safety.check_order(pf(positions=dup), prop()))


def test_risk_per_trade_and_aggregate_limit():
    assert any("0.2%" in v for v in safety.check_order(pf(), prop(notional=9000.0, stop_pct=0.03)))
    pos = [{"symbol": "X", "sector": "Energy", "value": 9000.0, "stop_pct": 0.1}]    # 900 = 0.9% planned risk already
    v = safety.check_order(pf(positions=pos), prop(notional=9000.0, stop_pct=0.02))   # 900 + 180 = 1.08% > 1%
    assert any("aggregate" in x for x in v) and not any("0.2%" in x for x in v)


def test_sizing_displays_every_term():
    s = safety.size_position(0.025, pf(), prop(), 5e9, engineering_cap=2500.0)
    for k in ("allocation_ceiling", "available_cash", "remaining_stock_exposure", "remaining_sector_exposure", "risk_budget", "liquidity_1pct_adv",
              "aggregate_open_risk_room", "engineering_test_cap"):
        assert k in s["limits"]
    assert s["final_notional"] <= 2500.0


# --------------------------------------------------------------------------- broker
def test_real_money_endpoint_refused():
    with pytest.raises(broker.BrokerError):
        broker.AlpacaPaperBroker(base_url="https://api.alpaca.markets")


def test_client_order_id_deterministic():
    assert broker.client_order_id("engineering_test", "EV1", "AAPL") == broker.client_order_id("engineering_test", "EV1", "AAPL")
    assert broker.client_order_id("engineering_test", "EV1", "AAPL") != broker.client_order_id("engineering_test", "EV2", "AAPL")


def test_duplicate_order_attempt_prevented():
    b = broker.MockBroker()
    c = broker.client_order_id("engineering_test", "EV1", "AAPL")
    b.submit_buy("AAPL", 10, c, "engineering_test")
    r2 = b.submit_buy("AAPL", 10, c, "engineering_test")
    assert r2.get("duplicate_prevented") and b.submit_calls == 1


def test_partial_fill_recorded_and_reconcile_flags_difference():
    b = broker.MockBroker(fail_mode="partial")
    c = broker.client_order_id("engineering_test", "EV2", "MSFT")
    r = b.submit_buy("MSFT", 11, c, "engineering_test")
    assert r["status"] == "partially_filled" and r["filled_qty"] == 5
    rec = b.reconcile([{"symbol": "MSFT", "qty": 11}])       # local ledger believes 11
    assert not rec["ok"] and rec["position_differences"][0]["broker_qty"] == 5


def test_unknown_status_is_not_retried():
    b = broker.MockBroker(fail_mode="timeout")
    c = broker.client_order_id("engineering_test", "EV3", "NVDA")
    with pytest.raises(broker.UnknownOrderState):
        b.submit_buy("NVDA", 3, c, "engineering_test")
    assert store.q("SELECT status FROM orders WHERE client_order_id=?", (c,))[0]["status"] == "UNKNOWN"
    r = b.submit_buy("NVDA", 3, c, "engineering_test")       # second attempt must NOT reach the broker again
    assert r.get("duplicate_prevented") and b.submit_calls == 1
    assert c in b.reconcile([])["unknown_orders"]
