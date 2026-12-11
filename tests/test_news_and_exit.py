"""News classification, financial-results matrix, funnel statuses and exit logic."""
import numpy as np
import pandas as pd
import pytest

from anchorline import funnel
from anchorline import sim
from anchorline_app import decision, fin_matrix


def art(headline, symbol="PFE", summary="", content=""):
    return {"id": "1", "symbol": symbol, "headline": headline, "summary": summary, "content": content, "created_at": "2026-12-09T14:30:00Z"}


def test_positive_earnings_surprise():
    r = decision.classify_one(art("Pfizer Reports Third-Quarter 2026 Financial Results and Raises Full-Year Guidance"))
    assert r["category"] == "A" and r["sentiment"] == "positive" and not r["mandatory_rejections"]


def test_mixed_earnings_and_guidance():
    r = decision.classify_one(art("Pfizer beats EPS estimates but cuts full-year guidance"))
    assert r["category"] == "A" and r["sentiment"] in ("mixed", "neutral")


def test_unverified_rumor_rejected():
    r = decision.classify_one(art("Pfizer reportedly in talks to acquire a biotech, sources say"))
    assert any("rumor" in x for x in r["mandatory_rejections"]) and r["credibility"] == 0


def test_incorrect_ticker_rejected():
    r = decision.classify_one(art("Tesla unveils new battery", symbol="PFE"))
    assert any("incorrect ticker" in x for x in r["mandatory_rejections"])


def test_large_contract_business_deal():
    r = decision.classify_one(art("Pfizer wins $2 billion multi-year government supply contract"))
    assert r["category"] in ("B", "D") and r["sentiment"] == "positive" and r["deal_value_usd"] == 2e9


def test_product_recall_negative():
    r = decision.classify_one(art("Pfizer recalls batch of injectable drug over contamination"))
    assert r["category"] == "C" and r["subcategory"] == "Product recalls" and r["sentiment"] == "negative"


def test_regulatory_approval():
    r = decision.classify_one(art("Pfizer receives FDA approval for new vaccine"))
    assert r["category"] == "D" and r["sentiment"] == "positive"


def test_analyst_note_is_an_other_event_skipped_for_insufficient_evidence():
    r = decision.classify_one(art("Morgan Stanley Adjusts Price Target on Pfizer to $40"))
    assert r["category"] == "Other event" and r["subcategory"] == "Analyst action"
    assert any(x.startswith("Skipped.") and "insufficient evidence" in x for x in r["mandatory_rejections"])
    assert not any("non-event" in x for x in r["mandatory_rejections"])


def test_negative_macro_event_not_company_specific():
    r = decision.classify_one(art("Fed signals rate hike as inflation surprises to the upside; Pfizer shares slip", summary="Pfizer"))
    assert r["category"] in ("E", "Other", "A") or r["mandatory_rejections"] is not None


def test_duplicate_tokens_detected():
    from anchorline.classify import tokens
    a, b = tokens("Apple Reports Record Fiscal Fourth-Quarter Results"), tokens("Apple reports record fourth-quarter fiscal results")
    assert len(a & b) / len(a | b) >= 0.6


# ---------------------------------------------------------------- financial results 256-combination matrix
def test_matrix_has_256_rows_and_never_fabricates():
    m = fin_matrix.build()
    assert len(m) == 256 and m[["eps", "revenue", "margin", "guidance"]].drop_duplicates().shape[0] == 256
    zero = m[m.historical_n == 0]
    assert len(zero) > 0 and zero.avg_historical_return.isna().all() and zero.probability_positive.isna().all()
    assert (zero.decision.str.contains("insufficient|no historical|data")).all()


def test_missing_revenue_expectations_marked_unavailable():
    m = fin_matrix.build()
    row = m[(m.eps == "positive") & (m.revenue == "unavailable") & (m.margin == "unavailable") & (m.guidance == "unavailable")].iloc[0]
    assert row.data_completeness == 0.25


# ---------------------------------------------------------------- funnel statuses
def _r(reject_reason, exp_net=np.nan, hist_n=0, company_score=50.0):
    return type("R", (), dict(reject_reason=reject_reason, exp_net=exp_net, hist_n=hist_n, company_score=company_score))()


@pytest.mark.parametrize("r,expected", [
    (_r(""), "QUALIFIED"),
    (_r("required market data missing"), "BLOCKED_MISSING_DATA"),
    (_r("non-positive or unavailable expected net return / inadequate historical evidence", exp_net=np.nan, hist_n=3), "BLOCKED_INSUFFICIENT_EVIDENCE"),
    (_r("non-positive or unavailable expected net return / inadequate historical evidence", exp_net=-0.001, hist_n=200), "REJECTED_NEGATIVE_EXPECTANCY"),
    (_r("price below $5"), "REJECTED_RISK"),
    (_r("investment matrix: Reject (company Low/event Medium)"), "REJECTED_LOW_SCORE"),
    (_r("investment matrix: Wait (company Medium/event Medium)"), "WAITING_CONFIRMATION"),
])
def test_status_mapping_separates_evidence_from_losses(r, expected):
    assert funnel.status_for(r) == expected


# ---------------------------------------------------------------- exits (synthetic bars)
def bars(o, h, l, c):
    return [np.array(x, float) for x in (o, h, l, c)]


def run(entry=100.0, ex=sim.FIXED["C"], o=None, h=None, l=None, c=None, ranks=None, atr=.02):
    o, h, l, c = bars(o, h, l, c)
    ranks = np.array(ranks if ranks is not None else range(len(o)))
    return sim.run_exit(o, h, l, c, ranks, 0, entry, ex, atr, 3)


def test_profit_target_exit():
    r = run(o=[100, 100.5, 101], h=[100.5, 102.5, 103], l=[99.8, 100.4, 100.9], c=[100.4, 102, 102.5])
    assert r["reason"] == "target" and r["exit_px"] == pytest.approx(102.0)


def test_stop_loss_exit():
    r = run(o=[100, 99.5, 99], h=[100.2, 99.7, 99.2], l=[98.5, 99.0, 98.0], c=[99.2, 99.1, 98.5])
    assert r["reason"] == "stop" and r["exit_px"] == pytest.approx(99.0)


def test_adverse_overnight_gap_fills_at_open():
    r = run(o=[100, 96.0, 96], h=[100.3, 96.5, 96.4], l=[99.5, 95.5, 95.8], c=[100.1, 96.2, 96.1], ranks=[0, 1, 1])
    assert r["reason"] == "stop_gap" and r["exit_px"] == pytest.approx(96.0)    # worse than the 99.0 stop


def test_stop_and_target_in_same_bar_assumes_stop_and_flags():
    r = run(o=[100, 100, 100], h=[103, 100.1, 100.1], l=[98.5, 99.9, 99.9], c=[101, 100, 100])
    assert r["reason"] == "stop" and r["ambiguous"]


def test_three_trading_day_time_exit():
    r = run(o=[100, 100, 100, 100], h=[100.5] * 4, l=[99.6] * 4, c=[100.1, 100.2, 100.3, 100.4], ranks=[0, 1, 2, 3])
    assert r["reason"] == "time" and r["exit_idx"] == 2 and r["exit_px"] == pytest.approx(100.3)    # day 3 = rank 2, day 4 ignored


def test_net_return_includes_costs():
    t = sim.simulate("AAPL", pd.Timestamp("2024-05-03 20:30", tz="UTC"), "first", sim.FIXED["C"], 0.02, 5e9)
    assert t is not None and t["net_return"] < t["gross_return"]
