import numpy as np
import pandas as pd

from anchorline import engine
from anchorline_app import execution, identity, materiality, research_v2, tracker


# ---- P1 identity: the four reported contaminations + controls
def test_reported_mismappings_are_quarantined():
    assert identity.check("ORCL", "Oracle Commodity Holding Corp. Increases Private Placement to $150,000")["status"] == "QUARANTINED"
    assert identity.check("MRK", "UBS Downgrades Merck KGaA to 'Neutral'")["status"] == "QUARANTINED"
    assert identity.check("BAC", "BacTech Environmental Announces Financing")["status"] == "QUARANTINED"
    r = identity.check("LMT", "L3Harris Wins Contract Awarded by Lockheed Martin")
    assert r["status"] == "QUARANTINED" and r["rule"] == "participant_role"


def test_genuine_mappings_confirmed():
    assert identity.check("V", "Visa Announces Quarterly Dividend")["status"] == "CONFIRMED"
    assert identity.check("ORCL", "Oracle Reports Strong Cloud Revenue")["status"] == "CONFIRMED"


# ---- P2 materiality
def test_subcase_whole_word():
    assert materiality.refine_subcase("D", "Bank launches mobile banking app") != "Unfavorable regulations"
    assert materiality.refine_subcase("D", "Acme Subsidiary Opens Office") != "Subsidies"


def test_marketing_not_material_and_credibility_cannot_compensate():
    a = materiality.assess("C", "Product launches", "Brand Celebrates Anniversary Campaign")
    assert a["financial_significance"] < 45
    assert materiality.news_score_v2(100, 20, 100, 100) < materiality.NEWS_CUT
    assert materiality.assess("A", "Future guidance", "Acme Raises Full-Year Guidance")["financial_significance"] >= 80


def test_v2_weights_sum_to_one():
    assert abs(sum(research_v2.EV_V2.values()) - 1) < 1e-9
    assert abs(sum(research_v2.BUY_V2.values()) - 1) < 1e-9
    assert abs(sum(materiality.W_NEWS_V2.values()) - 1) < 1e-9


# ---- P6 tracker: price rising alone is not 'missed'
def _m(prices):
    n = len(prices)
    t0 = pd.Timestamp("2026-05-04 14:00", tz="UTC").value
    return {"X": {"t": np.array([t0 + i * 60 * 10 ** 9 for i in range(n)]), "o": np.array(prices, float), "h": np.array(prices, float) * 1.0005,
                  "l": np.array(prices, float) * .9995, "c": np.array(prices, float), "mod": np.array([570 + i % 390 for i in range(n)], dtype=np.int16),
                  "sess": np.array(["2026-05-04"] * n, dtype="datetime64[D]")}}


def test_tracker_incomplete_window_not_labelled():
    r = tracker.track_one("X", pd.Timestamp("2026-05-04 13:00", tz="UTC"), 5e7, _m([100] * 50))
    assert r["status"] == "INCOMPLETE"


def test_tracker_unknown_symbol():
    assert tracker.track_one("ZZZ", pd.Timestamp("2026-05-04", tz="UTC"), 5e7, {})["status"] == "INCOMPLETE"


# ---- P8 mocked Stage 3-5: portfolio + safety limits work even when Stage 2 yields nothing
def test_stage3_5_with_mock_candidate_and_mode_b_blocks_submit():
    cfg = engine.Config()
    row = dict(event_id="MOCK-1", symbol="AAA", sector="Tech", entry_time=pd.Timestamp("2026-05-04 15:00", tz="UTC"), exit_time=pd.Timestamp("2026-05-05 15:00", tz="UTC"),
               net_return=.01, stop_pct=.02, entry_price=50.0, adv_usd=5e8, event_time_utc=pd.Timestamp("2026-05-04 14:55", tz="UTC"))
    res = engine.run_portfolio(pd.DataFrame([row]), cfg, lambda r, p: (20.0, "Low", 90.0, "Full"))
    tr = res["trades"]
    assert len(tr) == 1 and tr.position_usd.iloc[0] <= cfg.single_cap * 100000 + 1
    ok, _, why = execution.may_submit({"status": "QUALIFIED"}, [], 1, tr.position_usd.iloc[0])
    assert not ok       # Mode B default: nothing is ever submitted
    res2 = engine.run_portfolio(pd.DataFrame([row]), cfg, lambda r, p: (20.0, "Low", 40.0, "Reject"))
    assert len(res2["trades"]) == 0


# ---- daily report card
def test_daily_report_builds_and_stores_pdf():
    from datetime import datetime
    from anchorline_app import daily_report, store
    day = datetime.now(daily_report.IST).date()
    s = daily_report.build(day)
    assert s["day"] == day.isoformat() and s["final"] is False and "grades" in s
    pdf = bytes(store.q("SELECT pdf FROM daily_reports WHERE day=?", (day.isoformat(),))[0]["pdf"])
    assert pdf.startswith(b"%PDF")
    perf = [g for g in s["grades"] if g["area"] == "Performance"][0]
    assert perf["grade"] == "not graded"       # too few trades to grade


def test_daily_report_endpoints():
    from datetime import datetime
    from fastapi.testclient import TestClient
    from anchorline_app import api, daily_report
    daily_report.build(datetime.now(daily_report.IST).date())
    c = TestClient(api.app)
    assert c.get("/api/daily-reports").json()[0]["overall"] is not None
    d = datetime.now(daily_report.IST).date().isoformat()
    r = c.get(f"/api/daily-reports/{d}.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert c.get("/api/daily-reports/../../etc.pdf").status_code in (400, 404)
