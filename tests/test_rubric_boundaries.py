"""Exact boundary tests for Stages 2-5 (numerical addendum). Numbers are taken from the brief; none is a validated threshold."""
import pytest

from anchorline import decide as D, engine as E, run_all
from anchorline_app import brain, safety


def test_history_formula_units_and_range():
    assert D.history_score(0.001) == pytest.approx(53.3) and D.history_score(-0.001) == pytest.approx(46.7)   # +/-0.10% as a DECIMAL return
    assert D.history_score(0.0) == 50 and D.history_score(0.05) == 100 and D.history_score(-0.05) == 0         # clipped to 0-100


def test_missing_surprise_reweights_proportionally_and_is_flagged():
    w = D.effective_event_weights({"ev_impact": 70, "ev_surprise": float("nan"), "ev_history": 50, "ev_persist": 60, "ev_market": 50})
    assert w["missing"] == ["ev_surprise"]
    assert w["effective"] == {"ev_impact": 0.4, "ev_history": 0.3333, "ev_persist": 0.1333, "ev_market": 0.1333}


def test_ten_percent_cap_room_with_held_and_pending():
    pf = safety.Portfolio(equity=100000.0, cash=100000.0, positions=[{"symbol": "AAA", "sector": "X", "value": 8000.0, "stop_pct": 0.01}],
                          pending=[{"symbol": "AAA", "sector": "X", "value": 1500.0}])
    prop = safety.Proposal("AAA", "X", 100.0, 0.0, 0.01, 5e8, 0.001, 5.0)
    sz = safety.size_position(0.10, pf, prop, 5e8)
    assert sz["limits"]["remaining_stock_exposure"] == pytest.approx(500.0)       # 10,000 - 8,000 - 1,500
    assert sz["final_notional"] <= 500.0
    prop.notional = 600.0
    assert "single-stock allocation limit breached" in " ".join(safety.check_order(pf, prop)) or "duplicate" in " ".join(safety.check_order(pf, prop))


def test_cash_is_left_after_a_ten_percent_position():
    pf = safety.Portfolio(equity=100000.0, cash=100000.0)
    prop = safety.Proposal("BBB", "Y", 100.0, 0.0, 0.01, 5e8, 0.001, 5.0)
    sz = safety.size_position(0.10, pf, prop, 5e8)
    assert sz["final_notional"] <= 10000.0 and pf.cash - sz["final_notional"] >= 90000.0


@pytest.mark.parametrize("score,cls", [(25.0, "Low"), (25.1, "Moderate"), (45.0, "Moderate"), (45.1, "Elevated"), (60.0, "Elevated"), (60.1, "High")])
def test_risk_class_boundaries_without_rounding(score, cls):
    assert E.risk_class(score) == cls


def test_risk_score_moves_in_the_intended_direction():
    scores = [E.risk_class(x) for x in (10, 30, 50, 70)]
    assert scores == ["Low", "Moderate", "Elevated", "High"]
    base = {"risk_volatility": 20, "risk_liquidity": 20, "risk_company": 0, "risk_market": 20}
    from anchorline import features as F
    assert F.risk_score({**base, "risk_volatility": 80}) > F.risk_score(base)                # more volatility -> more risk
    assert F.risk_score(base, portfolio_risk=90) > F.risk_score(base, portfolio_risk=10)      # more concentration -> more risk


def test_strategy_c_trigger_prices_for_a_100_entry():
    st = brain.active()["stage5"]["strategies"][brain.active()["stage5"]["selected_strategy"]]
    assert (st["target"], st["stop"]) == (0.02, 0.01)
    assert round(100 * (1 + st["target"]), 2) == 102.00 and round(100 * (1 - st["stop"]), 2) == 99.00       # trigger prices, not fills


def test_exit_upside_input_measures_upside_already_lost():
    low, high = run_all.giveback_score(0.03, 0.024), run_all.giveback_score(0.03, 0.006)
    assert round(low) == 20 and round(high) == 80
    assert round(0.15 * (high - low), 1) == 9.0            # the 9 extra sell-urgency points are intended: more upside LOST = more urgency
    assert run_all.giveback_score(0.0, -0.01) == 0.0       # nothing to give back
